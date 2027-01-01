// C++ matching engine: what was optimized and what each step bought.
// Data: data/engine.json, parsed from docs/cpp/BENCHMARKS.md.

import { h, barChart } from "../lib/chart.js";
import { num } from "../lib/format.js";
import { sectionHeader, statTiles, card, more } from "../lib/ui.js";

export default {
  id: "engine",
  nav: "Engine",
  data: ["engine"],
  render(el, { engine }) {
    const f = engine.final;
    sectionHeader(el, {
      index: "03",
      eyebrow: "C++ matching engine",
      title: "A limit order book, optimized one profile at a time",
      lede:
        "The strategy's orders go to a broker; this engine is the other side of the market, where orders meet. Price-time priority matching for limit and market orders, with cancels. A std::map baseline was " +
        "profiled, and each optimization removed the largest cost the profiler showed. The optimized book is " +
        "checked against a simple reference model on millions of randomized operations.",
    });

    el.append(statTiles([
      { label: "Throughput", value: `${num(f.mops, 1)}M ops/s`, note: `${num(f.mops / f.baseline_mops, 1)}× the baseline (${num(f.baseline_mops, 1)}M)` },
      { label: "p99 latency", value: `${f.p99} ns`, note: `from ${f.baseline_p99} ns` },
      { label: "p99.9 latency", value: `${f.p999} ns`, note: `from ${f.baseline_p999} ns` },
      { label: "Heap allocation in the hot path", value: `${num(engine.heap_share.final, 0)}%`, note: `of profile samples, from ${num(engine.heap_share.baseline, 1)}%` },
    ]));

    const items = (key) => engine.steps.map((s) => ({ label: s.label, sub: s.detail, value: s[key] }));
    const last = engine.steps.length - 1;

    const thr = card("Throughput by optimization step");
    barChart(thr, {
      items: items("mops"),
      format: (v) => `${num(v, 1)}M`,
      color: "var(--series-1)",
      accent: last,
      valueHeader: "M ops/s",
      seriesName: "Throughput",
      label: "Throughput in million operations per second after each optimization step",
      tableCaption: "Show values",
    });

    const lat = card("p99.9 latency by optimization step");
    barChart(lat, {
      items: items("p999"),
      format: (v) => `${Math.round(v)} ns`,
      color: "var(--series-1)",
      accent: last,
      valueHeader: "p99.9 ns",
      seriesName: "p99.9 latency",
      label: "p99.9 latency in nanoseconds after each optimization step",
      tableCaption: "Show values",
    });

    el.append(h("div", { class: "grid grid--2" }, thr, lat));

    el.append(more("how it is measured and verified", [h("div", { class: "grid grid--3 notes" },
      note("How it is measured",
        "2M operations of synthetic order flow (45% limit, 8% market, 47% cancel) at about 2,500 resting orders. " +
        "Single thread, Apple M1, Clang -O3, median of 5 runs."),
      note("How it is verified",
        "Differential tests replay randomized flows through the optimized book and a reference model and compare " +
        "every trade. Every benchmark run checks that all implementations produce the same trades."),
      note("Clock resolution",
        `The M1 clock advances in ${engine.clock_step_ns} ns steps, so per-operation latencies are multiples of it ` +
        "and include the clock read. Throughput and tail percentiles are the reliable comparisons."),
    )]));
  },
};

function note(title, text) {
  return h("div", { class: "note" }, h("h3", { text: title }), h("p", { text }));
}
