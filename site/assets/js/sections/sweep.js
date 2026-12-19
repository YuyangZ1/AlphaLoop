// C++ backtest kernel: the in-sample parameter sweep it makes cheap, how much
// faster it is than the Python reference, where that speed comes from (the
// ablation), and how closely the two agree.
// Data: data/sweep.json, written by `python -m scripts.sweep_backtest --export`.

import { h, heatmap, barChart } from "../lib/chart.js";
import { num, pct, int } from "../lib/format.js";
import { RAMP, rampColor, extent, rank } from "../lib/ramp.js";
import { sectionHeader, statTiles, card, more } from "../lib/ui.js";

export default {
  id: "sweep",
  nav: "Kernel",
  data: ["sweep"],
  render(el, { sweep }) {
    const { axes, cells, chosen, speed, parity, ablation, window: win } = sweep;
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
    const v = Object.fromEntries(ablation.variants.map((x) => [x.key, x]));
    const ms = (key) => v[key].ms_per_set;
    const ratio = (a, b) => ms(a) / ms(b);
    const times = (x) => `${num(x, x < 10 ? 1 : 0)}×`;

    sectionHeader(el, {
      index: "07",
      eyebrow: "C++ backtest kernel",
      title: "The backtest in C++, checked against Python",
      lede:
        "The signal, the monthly portfolio and the daily NAV also run in a C++ kernel, called from Python " +
        "through pybind11. The Python code stays the reference: tests compare the two on every rebalance date, " +
        "pick and daily NAV. The speed makes a parameter sweep cheap, and the sweep runs on in-sample data only.",
    });

    el.append(statTiles([
      { label: "Speed-up per parameter set", value: `${int(Math.round(speedup))}×`, note: `${num(speed.python_ms_per_set, 0)} ms in Python, ${num(speed.kernel_ms_per_set, 2)} ms in C++` },
      { label: "C++ over vectorised numpy", value: times(ratio("numpy-prefix-me", "cpp-prefix-me")), note: "same algorithm, same days, one thread" },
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

    // ---- Ablation: one change at a time -------------------------------------
    const steps = [
      { label: "Running sums", sub: "in pandas", value: ratio("A", "pandas-prefix-all") },
      { label: "pandas → numpy", sub: "same algorithm", value: ratio("pandas-prefix-all", "numpy-prefix-all") },
      { label: "Month-ends", sub: "rebalance days only", value: ratio("numpy-prefix-all", "numpy-prefix-me") },
      { label: "numpy → C++", sub: "same algorithm", value: ratio("numpy-prefix-me", "cpp-prefix-me") },
    ];
    const stepCard = card("Where the speed-up comes from",
      h("p", { class: "card-note", text: `Each step changes one thing. The steps multiply to ${times(speedup)}.` }));
    const times1 = (x) => `${num(x, 1)}×`;
    barChart(stepCard, {
      items: steps,
      format: times1,
      narrowLabelWidth: 118,
      color: "var(--series-1)",
      valueHeader: "Faster by",
      seriesName: "faster than the step before",
      label: `Speed-up by step: ${steps.map((x) => `${x.label} ${times1(x.value)}`).join(", ")}`,
      tableCaption: "Show values",
    });

    const algo = [
      { label: "numpy", sub: "month-ends", value: ratio("numpy-direct-me", "numpy-prefix-me") },
      { label: "C++", sub: "month-ends", value: ratio("cpp-direct-me", "cpp-prefix-me") },
      { label: "numpy", sub: "every day", value: ratio("numpy-direct-all", "numpy-prefix-all") },
      { label: "C++", sub: "every day", value: ratio("cpp-direct-all", "cpp-prefix-all") },
    ];
    const algoCard = card("Running sums against two-pass windows",
      h("p", { class: "card-note", text: "Whole backtest per set, same language and days, only the window method changes." }));
    barChart(algoCard, {
      items: algo,
      format: times,
      narrowLabelWidth: 118,
      color: "var(--series-1)",
      accent: 1,
      valueHeader: "Faster by",
      seriesName: "faster with running sums",
      label: `Running sums against two-pass windows: ${algo.map((x) => `${x.label} ${x.sub} ${times(x.value)}`).join(", ")}`,
      tableCaption: "Show values",
    });
    const detail = [h("div", { class: "grid grid--charts" }, stepCard), h("div", { class: "grid grid--charts" }, algoCard)];

    const lang = { pandas: "pandas", numpy: "numpy", cpp: "C++" };
    const winName = { rolling: "pandas rolling", direct: "two-pass", prefix: "running sums" };
    const table = h("table", { class: "metrics metrics--variants" });
    table.append(h("thead", {}, h("tr", {},
      ...["Variant", "Windows", "Signal days", "Signal", "Portfolio", "NAV", "ms per set", "vs pandas"]
        .map((t) => h("th", { text: t, scope: "col" })))));
    const body = h("tbody");
    for (const x of ablation.variants) {
      const tr = h("tr", x.key === "cpp-prefix-me" ? { class: "is-chosen" } : {});
      tr.append(h("th", { scope: "row", text: x.key === "A" ? "pandas (reference)" : lang[x.language] }));
      tr.append(h("td", { text: winName[x.window] }));
      tr.append(h("td", { text: x.every_day ? "every day" : "month-ends" }));
      for (const stage of ["signal", "portfolio", "nav"]) tr.append(h("td", { text: num(x.stage_ms[stage], 2) }));
      tr.append(h("td", { text: num(x.ms_per_set, x.ms_per_set < 10 ? 2 : 1) }));
      tr.append(h("td", { text: x.key === "A" ? "1×" : times(ms("A") / x.ms_per_set) }));
      body.append(tr);
    }
    table.append(body);
    detail.push(h("div", { class: "grid grid--charts" }, card("Every combination, timed",
      h("p", { class: "card-note", text:
        "The first measurement compared pandas with the finished kernel, which changes the language, the window method " +
        "and the days computed at once. This table varies them one at a time. Milliseconds per parameter set, median of " +
        `${ablation.rounds} interleaved rounds over all ${speed.grid_sets} sets, one thread; every variant reproduces the ` +
        "reference's picks exactly before it is timed." }),
      h("div", { class: "table-scroll table-scroll--open" }, table))));

    detail.push(h("div", { class: "grid grid--3 notes" },
      card("Same answer as Python",
        h("p", { text:
          `Across all ${parity.sets} parameter sets on the real in-sample panel, the kernel picks the same names on the same dates ` +
          "as the Python reference, and every daily NAV agrees to the last digit or two of a double. Quantile cut-offs " +
          "reproduce numpy's arithmetic exactly, so a name on the boundary is picked or dropped the same way." })),
      card("Window length",
        h("p", { text: (() => {
          const sc = ablation.scaling;
          const i = sc.lookback_months.length - 1;
          const m = sc.lookback_months[i];
          return `On a ${int(sc.panel.days)}-day by ${int(sc.panel.assets)}-stock panel, two-pass windows grow with the window: ` +
            `the C++ signal step takes ${num(sc.signal_ms["cpp-direct"][0], 1)} ms at ${sc.lookback_months[0]} month and ` +
            `${num(sc.signal_ms["cpp-direct"][i], 0)} ms at ${m}. Running sums stay near ${num(sc.signal_ms["cpp-prefix"][i], 1)} ms ` +
            `at any length. pandas' rolling windows are flat too, about ${num(sc.signal_ms["pandas-rolling"][i], 0)} ms for every day: ` +
            `they are already incremental, so pandas is slow for other reasons. The full grid of ${speed.grid_sets} sets takes ` +
            `${int(Math.round(gridMs))} ms, about ${num(gridPyS, 0)} s in pandas.`;
        })() })),
      card("Why in-sample only",
        h("p", { text:
          `The grid was run after the parameters were frozen, and only on in-sample data. The frozen cell ranks ` +
          `${place.rank} of ${place.of}. Sharpe runs from ${num(lo, 2)} to ${num(hi, 2)} and jumps between adjacent cells, ` +
          "which is what noise looks like; picking the best cell would fit it. The out-of-sample test ran once, with the frozen parameters." })),
    ));
    el.append(more("where the speed-up comes from, every variant timed, how it is checked", detail));
  },
};
