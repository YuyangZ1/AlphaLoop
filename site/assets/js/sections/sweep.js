// C++ backtest kernel: the in-sample parameter sweep it makes cheap, how much
// faster it is than the Python reference, and how closely the two agree.
// Data: data/sweep.json, written by `python -m scripts.sweep_backtest --export`.

import { h, heatmap } from "../lib/chart.js";
import { num, pct, int } from "../lib/format.js";
import { RAMP, rampColor, extent, rank } from "../lib/ramp.js";
import { sectionHeader, statTiles, card } from "../lib/ui.js";

export default {
  id: "sweep",
  nav: "Kernel",
  data: ["sweep"],
  render(el, { sweep }) {
    const { axes, cells, chosen, speed, parity, window: win } = sweep;
    const lbs = axes.lookback_months;
    const tops = axes.top_pct;
    const sharpe = cells.map((row) => row.map((c) => c.sharpe));
    const [lo, hi] = extent(sharpe);
    const cr = lbs.indexOf(chosen.lookback_months);
    const cc = tops.indexOf(chosen.top_pct);
    const chosenCell = cells[cr][cc];
    const place = rank(sharpe, chosenCell.sharpe);
    const speedup = speed.python_ms_per_set / speed.kernel_ms_per_set;
    const gridMs = speed.kernel_ms_per_set * speed.grid_sets;
    const gridPyS = (speed.python_ms_per_set * speed.grid_sets) / 1000;

    sectionHeader(el, {
      index: "04",
      eyebrow: "C++ backtest kernel",
      title: "The backtest in C++, checked against Python",
      lede:
        "The signal, the monthly portfolio and the daily NAV also run in a C++ kernel, called from Python " +
        "through pybind11. The Python code stays the reference: tests compare the two on every rebalance date, " +
        "pick and daily NAV. The speed makes a parameter sweep cheap, and the sweep runs on in-sample data only.",
    });

    el.append(statTiles([
      { label: "Speed-up per parameter set", value: `${int(Math.round(speedup))}×`, note: `${num(speed.python_ms_per_set, 0)} ms in Python, ${num(speed.kernel_ms_per_set, 2)} ms in C++` },
      { label: `Full grid, ${speed.grid_sets} sets`, value: `${int(Math.round(gridMs))} ms`, note: `about ${num(gridPyS, 0)} s in Python` },
      { label: "Picks that differ from Python", value: int(parity.pick_mismatches), note: `over ${int(parity.rebalances)} rebalances, ${int(parity.position_rows)} positions` },
      { label: "Largest NAV difference", value: parity.max_nav_rel_diff === 0 ? "0" : `< 1e${Math.ceil(Math.log10(parity.max_nav_rel_diff))}`, note: "relative, on any day of any set" },
    ]));

    const scale = (v) => rampColor((v - lo) / (hi - lo));
    const legend = h("div", { class: "heat-legend" },
      h("span", { class: "heat-scale" },
        h("span", { text: num(lo, 2) }),
        h("span", { class: "heat-bar", "aria-hidden": "true" }),
        h("span", { text: num(hi, 2) }),
        h("span", { text: "Sharpe" })),
      h("span", { class: "heat-key", text: `Frozen parameters: ${chosen.lookback_months}-month lookback, top ${pct(chosen.top_pct, 0)}` }),
    );
    legend.querySelector(".heat-bar").style.setProperty("--ramp", RAMP.join(", "));

    const note = h("p", { class: "card-note", text:
      `In-sample panel ${win.start} to ${win.end}. The volatility filter needs a year of history, so each backtest covers ` +
      `the last ${int(chosenCell.n_days)} trading days (${int(cells.at(-1)[0].n_days)} for a 12-month lookback). Every other parameter is frozen.` });
    const map = card("In-sample Sharpe ratio by parameter set", note, legend);
    heatmap(map, {
      rows: lbs.map((m) => `${m} mo`),
      cols: tops.map((t) => pct(t, 0)),
      values: sharpe,
      color: scale,
      format: (v) => num(v, 2),
      rowTitle: "Lookback",
      colTitle: "Share of names held (top by signal)",
      highlight: [cr, cc],
      cellLabel: (r, c) => `${lbs[r]}-month lookback · top ${pct(tops[c], 0)}`,
      details: (r, c) => {
        const x = cells[r][c];
        if (x.n_days === 0) return [["—", "no backtest"], ["—", ""], ["—", ""], ["0", ""]];
        return [
          [num(x.sharpe, 2), "Sharpe"],
          [pct(x.cagr, 1), "annualised return"],
          [pct(x.max_drawdown, 1), "max drawdown"],
          [int(x.n_days), "trading days"],
        ];
      },
      tableHead: ["Parameters", "Sharpe", "Annualised return", "Max drawdown", "Days"],
      label: `Heatmap of in-sample Sharpe ratio for ${lbs.length} lookbacks by ${tops.length} selection sizes, from ${num(lo, 2)} to ${num(hi, 2)}. ` +
        `The frozen parameters score ${num(chosenCell.sharpe, 2)}.`,
      tableCaption: "Show all values",
    });
    el.append(h("div", { class: "grid grid--charts" }, map));

    el.append(h("div", { class: "grid grid--3 notes" },
      card("Same answer as Python",
        h("p", { text:
          `Across all ${parity.sets} parameter sets on the real in-sample panel, the kernel picks the same names on the same dates ` +
          "as the Python reference, and every daily NAV agrees to the last digit or two of a double. Quantile cut-offs " +
          "reproduce numpy's arithmetic exactly, so a name on the boundary is picked or dropped the same way." })),
      card("Where the speed comes from",
        h("p", { text:
          "The Python reference builds rolling windows for every day and then reads about one row a month. The kernel " +
          "computes signals only on rebalance days, from running sums built once per panel, so each window costs the same " +
          "at any length. Returns are stored stock by stock, so a window is contiguous memory." })),
      card("Why in-sample only",
        h("p", { text:
          `The grid was run after the parameters were frozen, and only on in-sample data. The frozen cell ranks ` +
          `${place.rank} of ${place.of}. Sharpe runs from ${num(lo, 2)} to ${num(hi, 2)} and jumps between adjacent cells, ` +
          "which is what noise looks like; picking the best cell would fit it. The out-of-sample test ran once, with the frozen parameters." })),
    ));
  },
};
