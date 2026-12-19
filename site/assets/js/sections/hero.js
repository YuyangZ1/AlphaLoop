// Opening view: what AlphaLoop is, the loop it runs, and the headline numbers.
// Numbers are read from the data files so they always match the sections below.

import { h } from "../lib/chart.js";
import { pct, num } from "../lib/format.js";
import { statTiles } from "../lib/ui.js";
import { AUTHOR, LINKS } from "../profile.js";

const STAGES = ["Ingest", "Clean", "Split", "Signal", "Backtest", "Execute", "Audit"];

function byline() {
  const p = h("p", { class: "byline" }, h("span", { text: "Designed and built by " }), h("strong", { text: AUTHOR }));
  const links = h("span", { class: "byline-links" });
  for (const l of LINKS) links.append(h("a", { href: l.href, text: l.label }));
  p.append(links);
  return p;
}

export default {
  id: "top",
  data: ["strategy", "engine", "attribution"],
  render(el, { strategy, engine, attribution }) {
    const oos = strategy.periods.find((p) => p.id === "oos").metrics;
    const spy = attribution.windows.find((w) => w.id === "oos").vs_spy;
    const f = engine.final;
    // Annualized from a short window: the tiles say how long it is.
    const days = oos.strategy.n_days;

    const loop = h("ol", { class: "loop", "aria-label": "Pipeline stages" });
    STAGES.forEach((s, i) => loop.append(h("li", {}, h("span", { class: "loop-index", text: String(i + 1).padStart(2, "0") }), h("span", { text: s }))));

    el.append(
      h("div", { class: "hero" },
        h("p", { class: "eyebrow" }, h("span", { text: "Quant trading system · C++17 · Python" })),
        h("h1", {}, h("span", { class: "wordmark", text: "AlphaLoop" })),
        h("p", { class: "hero-sub", text: "A leakage-proof quant trading system in C++." }),
        byline(),
        h("p", { class: "hero-body", text:
          "An equity strategy taken from raw market data to live orders in one closed loop. " +
          "Every stage is built so that future data cannot reach past decisions: the out-of-sample " +
          "slice is locked until the final test, and the matching engine is verified against a reference model." }),
        loop,
        statTiles([
          { label: "Out-of-sample annualized return", value: pct(oos.strategy.ann_return), note: `${days} trading days · vs ${pct(oos.benchmark.ann_return)} equal-weight · ${pct(spy.spy_ann_return)} SPY` },
          { label: "Out-of-sample Sharpe ratio", value: num(oos.strategy.sharpe), note: `${days} trading days · vs ${num(oos.benchmark.sharpe)} equal-weight · ${num(spy.spy_ann_return / spy.spy_ann_vol)} SPY` },
          { label: "Matching engine throughput", value: `${num(f.mops, 1)}M`, note: `orders/s · ${num(f.mops / f.baseline_mops, 1)}× the std::map baseline` },
          { label: "Matching engine p99.9 latency", value: `${f.p999} ns`, note: `from ${f.baseline_p999} ns baseline` },
        ], "tiles--hero"),
        h("div", { class: "hero-links" },
          h("a", { class: "button button--primary", href: "#strategy", text: "See the results" }),
          h("a", { class: "button", href: "https://github.com/YuyangZ1/AlphaLoop", text: "View source on GitHub" }),
        ),
      ),
    );
  },
};
