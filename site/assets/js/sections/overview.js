// Overview: one card per section, each with its headline number and one
// sentence, linking to the section. Numbers are read from the same data files
// as the sections, so the two always agree.

import { h } from "../lib/chart.js";
import { pct, num, int } from "../lib/format.js";
import { sectionHeader } from "../lib/ui.js";

function item({ index, name, href, value, unit, text }) {
  return h("li", {},
    h("a", { class: "glance", href },
      h("span", { class: "glance-head" }, h("span", { class: "glance-index", text: index }), h("span", { text: name })),
      h("span", { class: "glance-value" }, h("strong", { text: value }), unit ? h("span", { text: unit }) : null),
      h("span", { class: "glance-text", text }),
    ));
}

export default {
  id: "overview",
  data: ["strategy", "attribution", "paper", "engine", "itch", "sweep", "engineering"],
  render(el, { strategy, attribution, paper, engine, itch, sweep, engineering }) {
    const oos = strategy.periods.find((p) => p.id === "oos").metrics;
    const full = attribution.windows.find((w) => w.id === "oos").models.find((m) => m.id === "ff5_mom");
    const mom = full.loadings.MOM;
    const f = engine.final;
    const itchTotal = itch.days.reduce((s, d) => s + d.messages, 0);
    const itchSpeeds = itch.days.map((d) => d.speedup);
    const speedup = sweep.speed.python_ms_per_set / sweep.speed.kernel_ms_per_set;
    const e = engineering;
    const tests = e.cpp_tests + e.python_tests.unit + e.python_tests.integration;
    const caught = e.mutation.cpp[0] + e.mutation.python[0];
    const planted = e.mutation.cpp[1] + e.mutation.python[1];
    const live = paper.status !== "not_started" && paper.summary;

    sectionHeader(el, {
      index: "00",
      eyebrow: "Overview",
      title: "The project at a glance",
      lede:
        "One card per part of the system. Each section below opens with its headline numbers; " +
        "the tables, method and checks behind them are under its Details.",
    });

    const list = h("ul", { class: "glance-grid" });
    list.append(
      item({ index: "01", name: "Strategy", href: "#strategy",
        value: pct(oos.strategy.total_return, 1, true), unit: "out of sample",
        text: `Momentum on the S&P 500 over ${oos.strategy.n_days} held-back trading days, against ` +
          `${pct(oos.benchmark.total_return, 1, true)} equal-weight. Tested once.` }),
      item({ index: "02", name: "Attribution", href: "#attribution",
        value: num(mom.beta, 2), unit: `momentum loading, t = ${num(mom.t, 1)}`,
        text: "Regressed on the Fama-French five factors plus momentum: the return comes from the factor it was built for." }),
      item({ index: "03", name: "Paper trading", href: "#paper",
        value: live ? `${int(paper.summary.sessions)} days` : "Scheduled", unit: live ? "running" : "",
        text: "The frozen strategy trades an Alpaca paper account on its own, after every US close." }),
      item({ index: "04", name: "Matching engine", href: "#engine",
        value: `${num(f.mops, 1)}M`, unit: "orders/s",
        text: `C++ limit order book, ${num(f.mops / f.baseline_mops, 1)}× a std::map baseline; ` +
          `p99.9 latency ${f.baseline_p999} → ${f.p999} ns.` }),
      item({ index: "05", name: "Live book", href: "#orderbook",
        value: "Try it", unit: "in the browser",
        text: "The same C++ book compiled to WebAssembly: place orders and watch them match." }),
      item({ index: "06", name: "Real data", href: "#itch",
        value: `${num(itchTotal / 1e9, 1)}B`, unit: "NASDAQ messages",
        text: `${itch.days.length} trading days rebuilt order by order, ${num(Math.min(...itchSpeeds), 1)}–` +
          `${num(Math.max(...itchSpeeds), 1)}× faster than the baseline, ` +
          `${itch.days.reduce((s, d) => s + d.differences, 0)} differences between the books.` }),
      item({ index: "07", name: "Backtest kernel", href: "#sweep",
        value: `${int(Math.round(speedup))}×`, unit: "faster backtest",
        text: "The backtest in C++ through pybind11, with the same picks as Python on every rebalance." }),
      item({ index: "08", name: "Engineering", href: "#engineering",
        value: int(tests), unit: "tests",
        text: `Every suite mutation-tested: ${caught} of ${planted} planted bugs caught. CI gates every deploy.` }),
    );
    el.append(list);
  },
};
