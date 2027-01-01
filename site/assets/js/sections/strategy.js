// Strategy: what it does, how the out-of-sample data is locked away, and the
// checks that keep future data out of past decisions.
// Data: data/research.json (parameters and split dates only).

import { h } from "../lib/chart.js";
import { num, date as fmtDate } from "../lib/format.js";
import { sectionHeader, statTiles, card, chips, more } from "../lib/ui.js";

export default {
  id: "strategy",
  nav: "Strategy",
  data: ["research", "sweep"],
  render(el, { research, sweep }) {
    const p = research.params;
    sectionHeader(el, {
      index: "01",
      eyebrow: "Strategy research",
      title: "Research with the test data locked away",
      lede:
        `The strategy ranks the S&P 500 by ${p.lookback_months}-month return over volatility, skipping the most recent month, ` +
        `and holds the top ${Math.round(p.top_pct * 100)}% in equal weight. Parameters are set on in-sample data only. ` +
        "The out-of-sample data stays locked in code until the final test.",
    });

    el.append(chips([
      `${p.lookback_months}–${p.skip_months} risk-adjusted momentum`,
      `${p.vol_filter_months}-month volatility`,
      `Top ${Math.round(p.top_pct * 100)}%, equal weight`,
      `Rebalanced ${p.rebalance}`,
      `${p.cost_bps_per_side} bps cost per side`,
    ], "chips--params"));

    el.append(timeline(research.split));
    const x = research.exposure;
    const m = research.live_match;
    el.append(statTiles([
      { label: "Momentum exposure", value: `t = ${num(x.t, 1)}`, note: `loading ${num(x.loading, 2)} over ${x.days} trading days` },
      { label: "Exposure by period", value: `${x.windows.filter((w) => w.t >= 2).length} of ${x.windows.length}`, note: "periods with a significant momentum loading" },
      { label: "Live code against backtest", value: `${m.matched} of ${m.month_ends}`, note: "month-end portfolios identical, name for name" },
      { label: "Parameter sets swept", value: String(sweep.speed.grid_sets), note: "on in-sample data only" },
    ]));
    el.append(h("p", { class: "footnote", text:
      `Exposure: daily returns regressed on the ${x.model} factors, Newey-West standard errors. ` +
      "It measures what the portfolio holds, not how much it returns." }));

    el.append(more("exposure by period, how the research is checked", [exposureTable(x), h("div", { class: "grid grid--3 notes" },
      card("Statistical tests", h("p", { text:
        "Sharpe ratios with confidence intervals that allow for fat tails, a block bootstrap, and a deflated Sharpe " +
        "ratio that accounts for how many parameter sets were tried." })),
      card("Cost sensitivity", h("p", { text:
        "The same positions are rerun at every cost level, and the break-even cost is solved for." })),
      card("Factor attribution", h("p", { text:
        "Daily returns are regressed on the Fama-French five factors plus momentum, with Newey-West standard errors, " +
        "to see which exposures a portfolio holds." })),
    )]));
  },
};

function exposureTable(x) {
  const table = h("table", { class: "metrics" },
    h("thead", {}, h("tr", {}, ...["Period", "Momentum loading", "t-value"].map((t) => h("th", { scope: "col", text: t })))),
    h("tbody", {}, ...x.windows.map((w) => h("tr", {},
      h("th", { scope: "row", text: `${fmtDate(w.start)} – ${fmtDate(w.end)}` }),
      h("td", { text: num(w.loading, 2) }), h("td", { text: num(w.t, 1) })))));
  return h("div", { class: "grid grid--charts" }, card("The strategy holds the exposure it was designed for, in every period", table));
}

// Proportional bar of the trading days: in-sample, then out-of-sample.
function timeline(s) {
  const total = s.is_days + s.oos_days;
  const seg = (group, cls, days, label, sub) => {
    const d = h("div", { class: `tl-seg ${cls}` }, h("span", { class: "tl-label", text: label }), h("span", { class: "tl-sub", text: sub }));
    d.style.flexGrow = "1";
    const g = h("div", { class: `tl-group ${group}` }, d);
    g.style.flexGrow = String(days);
    return g;
  };
  return h("figure", { class: "timeline" },
    h("div", { class: "tl-axis" },
      h("span", { text: fmtDate(s.is_start) }),
      h("span", { class: "tl-axis-split", text: `Split · ${fmtDate(s.oos_start)}` }),
      h("span", { text: fmtDate(s.oos_end) })),
    h("div", { class: "tl-bar", role: "img", "aria-label":
      `${total} trading days: in-sample ${s.is_start} to ${s.is_end} (${s.is_days} days), out-of-sample ${s.oos_start} to ${s.oos_end} (${s.oos_days} days).` },
      seg("tl-group--is", "tl-bt", s.is_days, "In-sample", `${s.is_days} days · research happens here`),
      h("div", { class: "tl-split", "aria-hidden": "true" }, h("span", { text: "Lock" })),
      seg("tl-group--oos", "tl-bt tl-bt--oos", s.oos_days, "Out-of-sample", `${s.oos_days} days · held back`)),
    h("figcaption", { text:
      `${total} trading days, split by date. Loading the held-back slice requires an explicit acknowledge_lock=True, ` +
      "and tests check the split for overlap and look-ahead." }));
}
