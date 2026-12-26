// Factor attribution: the strategy against SPY, and its daily returns
// regressed on the Fama-French five factors plus momentum, for each backtest
// window. Data: data/attribution.json (python -m scripts.attribution --export)
// and data/strategy.json for the strategy's own NAV.

import { h, lineChart, divergingBars } from "../lib/chart.js";
import { pct, num } from "../lib/format.js";
import { rank } from "../lib/ramp.js";
import { sectionHeader, statTiles, card, segmented, more, windowOrder } from "../lib/ui.js";

const STRATEGY_COLOR = "var(--series-1)";
const SPY_COLOR = "var(--series-ref)";
const FULL = "ff5_mom";

export default {
  id: "attribution",
  nav: "Attribution",
  data: ["attribution", "strategy", "sweep"],
  render(el, { attribution: a, strategy, sweep }) {
    sectionHeader(el, {
      index: "02",
      eyebrow: "Attribution",
      title: "Where the returns come from",
      lede:
        "The strategy against SPY, and its daily returns regressed on the Fama-French five factors plus momentum. " +
        "A momentum strategy should load on momentum; the question is how much of the return that explains, " +
        "and what is left over as alpha.",
    });

    const body = h("div", { class: "period-body" });
    const windows = windowOrder(a.windows);                  // out-of-sample first
    el.append(
      h("div", { class: "toolbar" },
        segmented("Backtest window", windows.map((w) => ({ value: w.id, label: w.label })), "oos",
          (id) => renderWindow(body, a, strategy, sweep, id))),
      body,
    );
  },
};

const factorName = (a, id) => a.factors.find((f) => f.id === id)?.name ?? id;
const fullModel = (models) => models.find((m) => m.id === FULL);
const tval = (t) => `t = ${num(t, 1)}`;

function renderWindow(body, a, strategy, sweep, id) {
  const w = a.windows.find((x) => x.id === id);
  const s = w.vs_spy;
  const full = fullModel(w.models);
  const mom = full.loadings.MOM;
  const wasOpen = body.querySelector(":scope > details.more")?.open ?? false;
  body.replaceChildren();

  body.append(statTiles([
    { label: "Return vs SPY", value: pct(s.excess_total_return, 1, true), note: `Strategy ${pct(s.total_return, 1, true)} · SPY ${pct(s.spy_total_return, 1, true)}` },
    { label: "Beta to SPY", value: num(s.beta, 2), note: `Correlation with SPY ${num(s.correlation, 2)}` },
    { label: "Momentum loading", value: num(mom.beta, 2), note: `${tval(mom.t)} · ${full.label}` },
    { label: "Variance explained by factors", value: pct(full.r2, 0),
      note: `R², daily returns · alpha ${pct(full.alpha_ann, 1, true)} a year, ${tval(full.alpha_t)}` },
  ]));

  // Cumulative return, both from the close of the first backtest day.
  const period = strategy.periods.find((p) => p.id === id);
  // On the attribution's days: it can end before the backtest does.
  const nav = period.series.strategy.slice(0, w.dates.length);
  const growth = card("Cumulative return against SPY");
  lineChart(growth, {
    dates: w.dates,
    series: [
      { name: "Strategy", short: "Strategy", color: STRATEGY_COLOR, values: nav.map((v) => v / nav[0] - 1) },
      { name: "SPY, dividends reinvested", short: "SPY", color: SPY_COLOR, dash: true, values: w.spy_nav.map((v) => v - 1) },
    ],
    format: (v, d = 1) => pct(v, d, true),
    zero: true,
    tickUnit: 100,
    height: 240,
    label: `${w.label} cumulative return of the strategy and SPY`,
    tableCaption: "Show daily values",
  });

  // Decomposition of the annualized excess return under the full model.
  const items = Object.entries(full.contributions).map(([f, v]) => ({
    label: factorName(a, f), sub: `loading ${num(full.loadings[f].beta, 2)}, ${tval(full.loadings[f].t)}`, value: v,
  }));
  items.push({ label: "Alpha", sub: `${tval(full.alpha_t)}`, value: full.alpha_ann, separate: true });
  const decomp = card("What the excess return is made of",
    h("p", { class: "card-note", text:
      `${pct(full.excess_return_ann, 1)} a year over T-bills, split by the ${full.label} model: ` +
      "each factor's loading times its average return, plus alpha. The parts add up to the total." }));
  divergingBars(decomp, {
    items,
    format: (v) => pct(v, 1, true),
    posColor: "var(--bid)",
    negColor: "var(--ask)",
    label: `${w.label}: annualized excess return of ${pct(full.excess_return_ann, 1)} split into factor contributions and alpha`,
    seriesName: "a year",
    valueHeader: "Contribution, a year",
    tableCaption: "Show values",
  });

  body.append(h("div", { class: "grid grid--2 grid--top" }, growth, decomp));
  body.append(more("loadings by model, risk against SPY, how to read the numbers", [
    h("div", { class: "grid grid--2 grid--top" }, modelTable(a, w), spyTable(w)),
    readings(a, w, strategy, sweep),
  ], wasOpen));
  body.append(h("p", { class: "footnote", text:
    `Daily returns over ${w.start} – ${w.end} (${s.n_days} days, from the close of the first backtest day). ` +
    (w.end < period.end ? `The factor data is published with a lag and ends on ${w.end}; the backtest itself runs to ${period.end}. ` : "") +
    `Newey-West standard errors with ${full.lags} lags; |t| of about 2 or more is significant at 5%. ` +
    "SPY and the market factor include dividends; the strategy's returns are price returns only, which tilts every " +
    "comparison here slightly against it. Factors: Kenneth R. French Data Library, built from CRSP " +
    `${a.source.vintage.slice(0, 4)}-${a.source.vintage.slice(4)}. Annualized figures use 252 trading days.` }));
}

// Loadings and t-values for the three models side by side.
function modelTable(a, w) {
  const models = w.models;
  const cell = (m, f) => {
    const x = m.loadings[f];
    if (!x) return h("td", { class: "is-empty", text: "" });
    const td = h("td", {}, h("span", { text: num(x.beta, 2) }), h("span", { class: "tstat", text: ` (${num(x.t, 1)})` }));
    if (Math.abs(x.t) >= 2) td.classList.add("is-sig");
    return td;
  };
  const table = h("table", { class: "metrics metrics--models" });
  const head = h("tr", {}, h("th", { text: "" }), ...models.map((m) => h("th", { scope: "col", text: m.label.replace("Fama-French", "FF").replace("momentum", "Mom") })));
  table.append(h("thead", {}, head));
  const tb = h("tbody");
  const alphaRow = h("tr", {}, h("th", { scope: "row", text: "Alpha, a year" }), ...models.map((m) => {
    const td = h("td", {}, h("span", { text: pct(m.alpha_ann, 1, true) }), h("span", { class: "tstat", text: ` (${num(m.alpha_t, 1)})` }));
    if (Math.abs(m.alpha_t) >= 2) td.classList.add("is-sig");
    return td;
  }));
  tb.append(alphaRow);
  for (const f of a.factors) {
    if (!models.some((m) => m.loadings[f.id])) continue;
    tb.append(h("tr", {}, h("th", { scope: "row", text: f.name }), ...models.map((m) => cell(m, f.id))));
  }
  tb.append(h("tr", { class: "row-r2" }, h("th", { scope: "row", text: "R²" }), ...models.map((m) => h("td", { text: num(m.r2, 2) }))));
  table.append(tb);
  return card("Factor loadings by model",
    h("p", { class: "card-note", text: "t-values in brackets; bold where |t| ≥ 2. Each column adds factors to the one before." }),
    h("div", { class: "table-x" }, table));
}

function spyTable(w) {
  const s = w.vs_spy;
  const rows = [
    ["Total return", pct(s.total_return, 1, true), pct(s.spy_total_return, 1, true)],
    ["Annualized return", pct(s.ann_return), pct(s.spy_ann_return)],
    ["Annualized volatility", pct(s.ann_vol), pct(s.spy_ann_vol)],
    ["Beta to SPY", num(s.beta, 2), "1.00"],
    ["Tracking error", pct(s.tracking_error), "—"],
    ["Information ratio", num(s.information_ratio, 2), "—"],
    ["Up-day capture", num(s.up_capture, 2), "1.00"],
    ["Down-day capture", num(s.down_capture, 2), "1.00"],
  ];
  const table = h("table", { class: "metrics" });
  table.append(h("thead", {}, h("tr", {}, h("th", { text: "" }), h("th", { scope: "col", text: "Strategy" }), h("th", { scope: "col", text: "SPY" }))));
  const tb = h("tbody");
  for (const [k, x, y] of rows) tb.append(h("tr", {}, h("th", { scope: "row", text: k }), h("td", { text: x }), h("td", { text: y })));
  table.append(tb);
  return card("Against SPY",
    h("p", { class: "card-note", text: "Capture: the strategy's average return on days SPY rose (or fell), divided by SPY's." }),
    table);
}

// Four short readings, written from the numbers.
function readings(a, w, strategy, sweep) {
  const full = fullModel(w.models);
  const capm = w.models.find((m) => m.id === "capm");
  const pooled = fullModel(a.pooled);
  const poolName = a.windows.length > 2 ? "all windows" : "both windows";
  const mom = full.loadings.MOM;
  const momShare = full.contributions.MOM / full.excess_return_ann;
  const sig = (t) => Math.abs(t) >= 2;
  const load = (x) => `${num(x.beta, 2)} (${tval(x.t)})`;

  const first = sig(mom.t) && mom.beta > 0
    ? `Momentum loading ${load(mom)} in this window and ${load(pooled.loadings.MOM)} across ${poolName} pooled. ` +
      "The strategy holds the exposure it was built to hold."
    : `Momentum loading ${load(mom)} in this window, and ${load(pooled.loadings.MOM)} across ${poolName} pooled.`;

  let second = momShare > 0.25
    ? `Momentum accounts for ${pct(full.contributions.MOM, 1, true)} of the ${pct(full.excess_return_ann, 1)} yearly excess return. ` +
      `With the market alone, alpha is ${pct(capm.alpha_ann, 1, true)}; once the factors are included it is ` +
      `${pct(full.alpha_ann, 1, true)} (${tval(full.alpha_t)}). The return is explained by the factor the strategy targets.`
    : `The momentum factor itself returned little in this window, so it contributes ${pct(full.contributions.MOM, 1, true)}. ` +
      `The market carries most of the ${pct(full.excess_return_ann, 1)} yearly excess return, and alpha is ` +
      `${pct(full.alpha_ann, 1, true)} (${tval(full.alpha_t)}).`;
  // Only the in-sample window is where the parameters were set.
  if (w.vs_spy.excess_total_return < 0 && w.id === "is") {
    const { axes, cells, chosen } = sweep;
    const grid = cells.map((row) => row.map((c) => c.sharpe));
    const cell = cells[axes.lookback_months.indexOf(chosen.lookback_months)][axes.top_pct.indexOf(chosen.top_pct)];
    const place = rank(grid, cell.sharpe);
    second += ` Here the strategy trailed SPY by ${num(-100 * w.vs_spy.excess_total_return, 1)} points, although the parameters were set on this ` +
      `window: they were not picked for the best in-sample result, and rank ${place.rank} of ${place.of} in the parameter sweep.`;
  }

  // Tilts beyond momentum, and the in-sample test of where they come from.
  const v = (vid) => a.is_variants.find((x) => x.id === vid).model.loadings;
  const ret = v("return_only");
  const own = v("strategy");
  const hs = strategy.holdings.filter((x) => x.period === w.id);
  const always = Object.keys(hs[0].weights).filter((t) => hs.every((x) => t in x.weights)).sort();
  const third =
    `Investment loading ${load(full.loadings.CMA)} and profitability ${load(full.loadings.RMW)} here. ` +
    `In-sample, the strategy's tilts (investment ${num(own.CMA.beta, 2)}, profitability ${num(own.RMW.beta, 2)}) barely change ` +
    `when stocks are ranked by return alone, without dividing by volatility (${num(ret.CMA.beta, 2)}, ${num(ret.RMW.beta, 2)}). ` +
    `So they come from which stocks were winning, not from the volatility scaling: momentum takes on the style of recent winners. ` +
    `Held at every ${w.label.toLowerCase()} rebalance: ${always.join(", ")}.`;

  const fourth =
    `R² rises from ${num(capm.r2, 2)} with the market alone to ${num(full.r2, 2)} with all six factors. ` +
    `With ${full.n_days} days in this window, an alpha would have to exceed about ` +
    `±${pct(2 * Math.abs(full.alpha_ann / full.alpha_t), 0)} a year to stand out from zero.`;

  return h("div", { class: "grid grid--2 notes" },
    card("Momentum, as designed", h("p", { text: first })),
    card("What explains the return", h("p", { text: second })),
    card("Other tilts", h("p", { text: third })),
    card("How precise this is", h("p", { text: fourth })),
  );
}
