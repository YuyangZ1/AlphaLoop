// Strategy results: where the in-sample / out-of-sample split sits, and for
// each window the NAV against the equal-weight benchmark, drawdowns, metrics
// and the holdings at every rebalance. Data: data/strategy.json.

import { h, lineChart, barChart } from "../lib/chart.js";
import { pct, num, date as fmtDate } from "../lib/format.js";
import { sectionHeader, statTiles, card, chips, segmented, more, windowOrder } from "../lib/ui.js";

const STRATEGY_COLOR = "var(--series-1)";
const BENCH_COLOR = "var(--series-ref)";

export default {
  id: "strategy",
  nav: "Strategy",
  data: ["strategy", "attribution", "robustness"],
  render(el, { strategy, attribution, robustness }) {
    const p = strategy.params;
    sectionHeader(el, {
      index: "01",
      eyebrow: "Strategy",
      title: "Momentum, tested once out of sample",
      lede:
        `Ranks the S&P 500 by ${p.lookback_months}-month return over volatility, skipping the most recent month, ` +
        `and holds the top ${Math.round(p.top_pct * 100)}% in equal weight. Parameters were chosen on the in-sample ` +
        `window only. The out-of-sample window stayed locked in code until the final test, which was run once.`,
    });

    el.append(chips([
      `${p.lookback_months}–${p.skip_months} risk-adjusted momentum`,
      `${p.vol_filter_months}-month volatility`,
      `Top ${Math.round(p.top_pct * 100)}%, equal weight`,
      `Rebalanced ${p.rebalance}`,
      `${p.cost_bps_per_side} bps cost per side`,
    ], "chips--params"));

    el.append(timeline(strategy));

    const body = h("div", { class: "period-body" });
    const control = h("div", { class: "toolbar" },
      segmented("Backtest window", windowOrder(strategy.periods).map((q) => ({ value: q.id, label: q.label })), "oos",
        (id) => renderPeriod(body, strategy, attribution, robustness, id)),
    );
    el.append(control, body, robustnessBlock(robustness));
  },
};

// Proportional bar of the trading days: in-sample (warm-up, backtest), then
// out-of-sample, then the second out-of-sample window when it has run.
function timeline(strategy) {
  const s = strategy.split;
  const second = strategy.periods.find((q) => q.id === "oos2");
  const total = s.is_days + s.oos_days + (second ? s.oos2_days : 0);
  const isBt = strategy.periods.find((q) => q.id === "is").series.dates.length;
  const oosBt = strategy.periods.find((q) => q.id === "oos").series.dates.length;

  const seg = (cls, days, label, sub) => {
    const d = h("div", { class: `tl-seg ${cls}` }, h("span", { class: "tl-label", text: label }), sub ? h("span", { class: "tl-sub", text: sub }) : null);
    d.style.flexGrow = String(days);
    return d;
  };

  const wrap = h("figure", { class: "timeline" });
  const bar = h("div", { class: "tl-bar", role: "img", "aria-label":
    `${total} trading days: in-sample ${s.is_start} to ${s.is_end} (${s.is_days} days), out-of-sample ${s.oos_start} to ${s.oos_end} (${s.oos_days} days).` });
  const is = h("div", { class: "tl-group tl-group--is" },
    seg("tl-warm", s.is_days - isBt, "Signal history", "12-month look-back"),
    seg("tl-bt", isBt, "In-sample backtest", `${isBt} days · parameters tuned here`),
  );
  is.style.flexGrow = String(s.is_days);
  const oos = h("div", { class: "tl-group tl-group--oos" },
    seg("tl-wait", s.oos_days - oosBt, "", ""),
    seg("tl-bt tl-bt--oos", oosBt, "Out-of-sample test", `${oosBt} days · run once`),
  );
  oos.style.flexGrow = String(s.oos_days);
  bar.append(is, h("div", { class: "tl-split", "aria-hidden": "true" }, h("span", { text: "Lock" })), oos);
  if (second) {
    const bt2 = second.series.dates.length;
    const oos2 = h("div", { class: "tl-group tl-group--oos" },
      seg("tl-wait", s.oos2_days - bt2, "", ""),
      seg("tl-bt tl-bt--oos", bt2, "Second out-of-sample", `${bt2} days · run once`),
    );
    oos2.style.flexGrow = String(s.oos2_days);
    bar.setAttribute("aria-label", bar.getAttribute("aria-label") +
      ` Second out-of-sample ${s.oos2_start} to ${s.oos2_end} (${s.oos2_days} days), after the research data ended.`);
    bar.append(h("div", { class: "tl-split tl-split--data", "aria-hidden": "true" }, h("span", { text: "New data" })), oos2);
  }

  const research = s.is_days + s.oos_days;
  wrap.append(
    h("div", { class: "tl-axis" },
      h("span", { text: fmtDate(s.is_start) }),
      h("span", { class: "tl-axis-split", text: `Split · ${fmtDate(s.oos_start)}` }),
      h("span", { text: fmtDate(second ? s.oos2_end : s.oos_end) }),
    ),
    bar,
    h("figcaption", { text:
      `${research} trading days of research data, split by date: the first ${Math.round((100 * s.is_days) / research)}% for research, the last ` +
      `${Math.round((100 * s.oos_days) / research)}% held back. Loading the held-back slice requires an explicit ` +
      `acknowledge_lock=True, and the split is checked by tests for overlap and look-ahead.` +
      (second ? ` The second out-of-sample window, ${fmtDate(s.oos2_start, "short")} – ${fmtDate(s.oos2_end)}, is data that did not exist when the ` +
        "parameters were frozen, tested once with them." : "") }),
  );
  return wrap;
}

function renderPeriod(body, strategy, attribution, robustness, id) {
  const period = strategy.periods.find((q) => q.id === id);
  const { series, metrics } = period;
  const ms = metrics.strategy;
  // SPY figures only when the attribution covers the same days (the factor
  // data can end before a recent window does).
  const aw = attribution.windows.find((x) => x.id === id);
  const spy = aw && aw.end === period.end ? aw.vs_spy : null;
  const spyRet = spy ? ` · SPY ${pct(spy.spy_ann_return)}` : "";
  const spySharpe = spy ? ` · SPY ${num(spy.spy_ann_return / spy.spy_ann_vol)}` : "";
  const mb = metrics.benchmark;
  const wasOpen = body.querySelector(":scope > details.more")?.open ?? false;
  body.replaceChildren();

  body.append(statTiles([
    { label: "Annualized return", value: pct(ms.ann_return),
      note: `Equal-weight ${pct(mb.ann_return)}${spyRet}` },
    { label: "Sharpe ratio", value: num(ms.sharpe), note: `Equal-weight ${num(mb.sharpe)}${spySharpe}` },
    { label: "Max drawdown", value: pct(ms.max_drawdown), note: `Equal-weight ${pct(mb.max_drawdown)}` },
    { label: "Total return", value: pct(ms.total_return, 1, true), note: `${fmtDate(period.start, "short")} – ${fmtDate(period.end)}` },
  ]));
  if (id === "oos2") {
    const m = robustness.momentum;
    body.append(h("p", { class: "period-note", text:
      `${fmtDate(m.start, "short")} – ${fmtDate(m.end)}: momentum factor ${pct(m.factor_return, 1, true)}, ` +
      `strategy ${pct(m.strategy_return, 1, true)}.` }));
  }

  const cum = (v) => v.map((x) => x / v[0] - 1);
  const named = [
    { name: "Strategy", short: "Strategy", color: STRATEGY_COLOR },
    { name: "Equal-weight S&P 500 universe", short: "Equal-weight", color: BENCH_COLOR, dash: true },
  ];

  const growth = card("Cumulative return");
  lineChart(growth, {
    dates: series.dates,
    series: [
      { ...named[0], values: cum(series.strategy) },
      { ...named[1], values: cum(series.benchmark) },
    ],
    format: (v, d = 1) => pct(v, d, true),
    zero: true,
    tickUnit: 100,
    label: `${period.label} cumulative return of the strategy and the equal-weight benchmark`,
    tableCaption: "Show daily values",
  });

  const dd = card("Drawdown from previous peak");
  lineChart(dd, {
    dates: series.dates,
    series: [
      { ...named[0], values: series.strategy_dd, area: true },
      { ...named[1], values: series.benchmark_dd },
    ],
    format: (v, d = 1) => pct(v, d),
    zero: true,
    tickUnit: 100,
    height: 200,
    label: `${period.label} drawdown of the strategy and the equal-weight benchmark`,
    tableCaption: "Show daily values",
  });

  body.append(h("div", { class: "grid grid--charts" }, growth));
  body.append(more("drawdown, all metrics, holdings at each rebalance", [
    h("div", { class: "grid grid--charts" }, dd),
    h("div", { class: "grid grid--2 grid--top" }, metricsTable(period), holdings(strategy, id)),
  ], wasOpen));
  body.append(h("p", { class: "footnote", text:
    "Benchmark: every stock in the same universe, equal-weighted and rebalanced daily, without costs. " +
    "Strategy returns are net of transaction costs. Annualized figures use 252 trading days." }));
}

function metricsTable(period) {
  const ms = period.metrics.strategy;
  const mb = period.metrics.benchmark;
  const rows = [
    ["Annualized return", pct(ms.ann_return), pct(mb.ann_return)],
    ["Annualized volatility", pct(ms.ann_vol), pct(mb.ann_vol)],
    ["Sharpe ratio", num(ms.sharpe), num(mb.sharpe)],
    ["Max drawdown", pct(ms.max_drawdown), pct(mb.max_drawdown)],
    ["Total return", pct(ms.total_return, 1, true), pct(mb.total_return, 1, true)],
    ["Positive days", pct(ms.hit_rate), pct(mb.hit_rate)],
    ["Trading days", String(ms.n_days), String(mb.n_days)],
  ];
  const table = h("table", { class: "metrics" });
  table.append(h("thead", {}, h("tr", {}, h("th", { text: "" }), h("th", { scope: "col", text: "Strategy" }), h("th", { scope: "col", text: "Equal-weight" }))));
  const tb = h("tbody");
  for (const [k, a, b] of rows) tb.append(h("tr", {}, h("th", { scope: "row", text: k }), h("td", { text: a }), h("td", { text: b })));
  table.append(tb);
  return card(`${period.label} metrics`, table);
}

// Names changed at a rebalance: "±27" when as many left as joined.
function delta(hd, strategy) {
  if (hd === strategy.holdings[0]) return "start";
  const a = hd.added.length;
  const r = hd.removed.length;
  return a === r ? `±${a}` : `+${a} −${r}`;
}

function holdings(strategy, id) {
  const list = strategy.holdings.filter((x) => x.period === id);
  const c = card("Holdings at each rebalance");
  const detail = h("div", { class: "holdings-detail" });
  const dates = h("div", { class: "rebalance-list", role: "tablist", "aria-label": "Rebalance dates" });

  const show = (k) => {
    [...dates.children].forEach((b, i) => {
      b.setAttribute("aria-selected", String(i === k));
      b.tabIndex = i === k ? 0 : -1;
    });
    const hd = list[k];
    const names = Object.keys(hd.weights);
    const weights = Object.values(hd.weights);
    const equal = Math.max(...weights) - Math.min(...weights) < 1e-6;
    const added = new Set(hd.added);
    detail.replaceChildren(
      h("p", { class: "holdings-summary", text:
        `${names.length} names` + (equal ? `, ${pct(weights[0], 2)} each` : "") +
        (hd === strategy.holdings[0] ? " · initial portfolio" : ` · ${hd.added.length} added, ${hd.removed.length} removed`) }),
    );
    const grid = h("ul", { class: "tickers" });
    for (const t of names.sort()) {
      const li = h("li", { class: added.has(t) ? "is-new" : "", text: t });
      li.title = `${t}: ${pct(hd.weights[t], 2)}${added.has(t) ? " (added)" : ""}`;
      grid.append(li);
    }
    detail.append(grid);
    if (hd.added.length) detail.append(h("p", { class: "legend-note" }, h("span", { class: "swatch-new" }), h("span", { text: "Added at this rebalance" })));
    if (hd.removed.length) detail.append(h("p", { class: "removed", text: `Removed: ${hd.removed.join(", ")}` }));
  };

  list.forEach((hd, k) => {
    const b = h("button", { type: "button", role: "tab" }, h("span", { text: fmtDate(hd.date, "short") }),
      h("span", { class: "rebalance-delta", text: delta(hd, strategy) }));
    b.addEventListener("click", () => show(k));
    dates.append(b);
  });
  dates.addEventListener("keydown", (ev) => {
    if (ev.key !== "ArrowLeft" && ev.key !== "ArrowRight") return;
    const k = [...dates.children].findIndex((b) => b.getAttribute("aria-selected") === "true");
    const j = Math.max(0, Math.min(list.length - 1, k + (ev.key === "ArrowRight" ? 1 : -1)));
    show(j);
    dates.children[j].focus();
  });
  show(list.length - 1);
  c.append(dates, detail);
  return c;
}

// Robustness checks: keywords, and how the out-of-sample return depends on
// the cost per side. Data: data/robustness.json (docs/ROBUSTNESS.md).
function robustnessBlock(r) {
  const c = r.costs;
  const both = c.total_return.oos_both;
  const shown = [0, c.assumed_bps, 20, 50];
  const chart = card("Out-of-sample return by cost per side");
  barChart(chart, {
    items: shown.map((b) => ({ label: `${b} bps`, sub: b === c.assumed_bps ? "assumed" : "", value: both[c.bps.indexOf(b)] })),
    format: (v) => pct(v, 1, true),
    color: "var(--series-1)",
    accent: 1,
    label: "Total return over both out-of-sample windows at each cost per side",
    seriesName: "Both out-of-sample windows",
    labelHeader: "Cost per side",
    valueHeader: "Total return",
    tableCaption: "Show values",
    narrowLabelWidth: 72,
  });
  const be = c.breakeven_bps.oos_both;
  const wrap = h("div", { class: "robustness" },
    h("h3", { class: "subhead", text: "Robustness" }),
    chips([
      "Two out-of-sample windows",
      `Deflated Sharpe over ${r.deflated.n_trials} parameter sets`,
      "Bootstrap confidence intervals",
      "Cost sensitivity",
    ]),
    h("div", { class: "grid grid--charts" }, chart),
    h("p", { class: "footnote", text:
      `Both out-of-sample windows, parameters frozen. Break-even at ${Math.round(be)} bps per side, ` +
      `${Math.round(be / c.assumed_bps)}× the ${c.assumed_bps} bps assumed.` }),
  );
  return wrap;
}

