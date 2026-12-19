// Paper trading: the frozen strategy running on a schedule against an
// Alpaca paper account. Data: data/paper.json, built in CI from the
// paper-ledger branch (python -m scripts.paper_site).

import { h, lineChart } from "../lib/chart.js";
import { pct, int, date } from "../lib/format.js";
import { sectionHeader, statTiles, card, chips, more } from "../lib/ui.js";

const STRATEGY_COLOR = "var(--series-1)";
const SPY_COLOR = "var(--series-ref)";
const WORKFLOW_URL = "https://github.com/YuyangZ1/AlphaLoop/actions/workflows/paper.yml";

export default {
  id: "paper",
  nav: "Paper trading",
  data: ["paper"],
  render(el, { paper: p }) {
    sectionHeader(el, {
      index: "03",
      eyebrow: "Paper trading",
      title: "The strategy, running on a schedule",
      lede:
        "The frozen strategy trades an Alpaca paper account on its own. After every US close a scheduled job " +
        "records the account; on the last trading day of each month it rebuilds the portfolio from that day's data " +
        "and sends the orders for the next open. The parameters are the ones tested out-of-sample, unchanged.",
    });

    if (p.status === "not_started") {
      el.append(statTiles([
        { label: "Status", value: "Scheduled", note: "No rebalance executed yet" },
        { label: "Next rebalance", value: p.next_rebalance ? date(p.next_rebalance) : "Month-end",
          note: "Last trading day of the month" },
      ], "tiles--2"));
    }
    const detail = p.status === "not_started" ? [] : renderRunning(el, p);
    el.append(more(detail.length ? "rebalances, holdings, how it runs, safeguards" : "how it runs, safeguards", [
      ...detail,
      h("div", { class: "grid grid--2 grid--top" }, howItRuns(p), safeguards()),
    ]));
    el.append(h("p", { class: "footnote", text:
      "Paper trading: Alpaca simulates the fills against live quotes, with no commissions; no real money is involved. " +
      "Account values are Alpaca's daily portfolio history. SPY is its total return, dividends reinvested, over the same days. " +
      "Returns run from the close of the day the first orders were sent." }));
  },
};

function renderRunning(el, p) {
  const s = p.summary;
  const last = p.rebalances[0];
  el.append(statTiles([
    { label: "Return since start", value: s ? pct(s.total_return, 1, true) : "—",
      note: s ? `SPY ${pct(s.spy_total_return, 1, true)} over the same days` : "First day not yet reported" },
    { label: "Against SPY", value: s ? pct(s.excess_return, 1, true) : "—",
      note: "Difference in total return" },
    { label: "Trading days", value: s ? int(s.sessions) : "0", note: `Since ${date(p.start)}` },
    { label: "Next rebalance", value: p.next_rebalance ? date(p.next_rebalance, "short") : "—",
      note: `Last: ${date(last.date, "short")} · ${last.names} names` },
  ]));

  const growth = card("Account against SPY since the start");
  if (p.dates.length >= 2) {
    lineChart(growth, {
      dates: p.dates,
      series: [
        { name: "Paper account", short: "Account", color: STRATEGY_COLOR, values: p.strategy },
        { name: "SPY, dividends reinvested", short: "SPY", color: SPY_COLOR, dash: true, values: p.spy },
      ],
      format: (v, d = 1) => pct(v, d, true),
      zero: true,
      tickUnit: 100,
      height: 240,
      label: "Cumulative return of the paper account and SPY since trading started",
      tableCaption: "Show daily values",
    });
  } else {
    growth.append(h("p", { class: "card-note", text:
      "The curve starts once Alpaca has reported two trading days; the job adds one point after every close." }));
  }

  el.append(h("div", { class: "grid grid--charts" }, growth));
  // The rest goes behind the section's Details.
  return [
    h("div", { class: "grid grid--charts" }, rebalanceTable(p)),
    h("div", { class: "paper-holdings" }, card(`Held since the ${date(p.holdings.date)} rebalance (${p.holdings.tickers.length} names, equal weight)`,
      chips(p.holdings.tickers, "chips--tickers"))),
  ];
}

function rebalanceTable(p) {
  const table = h("table", { class: "metrics metrics--plain" });
  table.append(h("thead", {}, h("tr", {},
    h("th", { scope: "col", class: "is-left", text: "Signal date" }),
    h("th", { scope: "col", class: "col-traded", text: "Traded" }),
    ...["Names", "Filled", "Turnover"].map((t) => h("th", { scope: "col", text: t })))));
  const tb = h("tbody");
  for (const r of p.rebalances) {
    const filled = r.filled === null ? `${r.orders} sent` : `${r.filled} of ${r.orders}`;
    tb.append(h("tr", {},
      h("th", { scope: "row", text: date(r.date) }),
      h("td", { class: "col-traded", text: date(r.traded_on) }),
      h("td", { text: int(r.names) }),
      h("td", { text: filled }),
      h("td", { text: pct(r.turnover, 0) }),
    ));
    if (r.added.length || r.removed.length) {
      tb.append(h("tr", { class: "row-detail" }, h("td", { colspan: "5", text:
        `In: ${r.added.join(", ") || "none"} · Out: ${r.removed.join(", ") || "none"}` })));
    }
  }
  table.append(tb);
  return card("Rebalances",
    h("p", { class: "card-note", text:
      "Filled: orders filled of those sent. Turnover: the value traded as a share of the account. " +
      "Orders go out after the close and fill at the next open." }),
    h("div", { class: "table-x" }, table));
}

function howItRuns(p) {
  const steps = [
    "Weekdays after the US close, a GitHub Actions job finds the last completed NYSE session.",
    "It records the fills of earlier orders, the account's value and SPY's return for the day.",
    "On the last session of a month it downloads two years of daily bars for the S&P 500 list, cleans them with the research rules, and computes the target weights with the frozen parameters.",
    "It plans the orders that move the account to those weights, sells first, and sends them for the next open.",
    "Everything is committed to the ledger, and the site is rebuilt after the tests pass.",
  ];
  const list = h("ol", { class: "paper-steps" });
  for (const s of steps) list.append(h("li", { text: s }));
  return card("How it runs", list,
    h("p", { class: "card-note" },
      h("a", { href: p.ledger_url, text: "Ledger: every run, order and fill" }),
      " · ",
      h("a", { href: WORKFLOW_URL, text: "Workflow runs" })));
}

function safeguards() {
  const items = [
    "Paper endpoint only: the client refuses any other.",
    "A month that was missed is traded by the next run; an executed month is never traded twice.",
    "No rebalance while earlier orders are still open.",
    "Targets are checked before trading: 20–200 names from the universe, weights summing to about 1, none above the cap.",
    "Orders are checked too: no sale larger than the holding, no buying beyond the account's value.",
    "Weights use bars up to the signal date only; later prices cannot reach them.",
  ];
  const list = h("ul", { class: "paper-steps paper-steps--plain" });
  for (const s of items) list.append(h("li", { text: s }));
  return card("Safeguards", list);
}
