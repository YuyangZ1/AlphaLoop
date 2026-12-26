"""
Export the data files behind the showcase site (site/data/*.json).

    python -m scripts.export_site_data              # all five files
    python -m scripts.export_site_data --only engine

robustness.json   Significance and cost sensitivity of every backtest window
                  (docs/ROBUSTNESS.md). Needs the same local outputs.
strategy.json     Backtest results: daily NAV and drawdown of the strategy and
                  the equal-weight benchmark, metrics, and the holdings at each
                  rebalance. Needs the local research outputs (data/clean,
                  data/strategy), which are not in the repository, so the
                  generated file is committed.
engine.json       Matching-engine benchmark history, parsed from
                  docs/cpp/BENCHMARKS.md. CI regenerates it and fails if the
                  committed file is stale.
itch.json         A full NASDAQ ITCH day: books-alone timings and latency from
                  docs/cpp/BENCHMARKS.md, the queue audit and book comparison
                  from D-021, the default window from D-022; one row per day
                  of the twenty-day run (D-023). Whole-day
                  aggregates only (`check_itch_payload`); checked like
                  engine.json.
engineering.json  Test counts and mutation-testing scores. Counts come from
                  pytest and the GoogleTest binary; scores from docs.

The site is public, so strategy.json carries derived results only: NAV,
drawdown, metrics, tickers and portfolio weights. No price, volume or any
per-ticker market data is written. `check_strategy_payload` enforces this and
runs on every export and in the tests.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from functools import partial
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
if __package__ in (None, ""):
    # Run as a file: the project root first, so `attribution` is the package,
    # not scripts/attribution.py next to this file.
    sys.path.insert(0, str(ROOT))
SITE_DATA = ROOT / "site" / "data"
STRAT_DIR = ROOT / "data" / "strategy"
BENCHMARKS_MD = ROOT / "docs" / "cpp" / "BENCHMARKS.md"
PY_TESTING_MD = ROOT / "docs" / "TESTING.md"
CPP_TESTING_MD = ROOT / "docs" / "cpp" / "TESTING.md"
GTEST_BIN = ROOT / "cpp" / "build" / "engine_tests"
PY_MUTATION_RUN = "Run 1"          # research and execution pipeline
CPP_MUTATION_RUN = "Run 3"         # optimized OrderBook

NAV_DECIMALS = 5
WEIGHT_DECIMALS = 5


# --------------------------------------------------------------------------
# Strategy
# --------------------------------------------------------------------------

# Every key strategy.json may contain, by nesting level. Anything else fails
# the export, so a new field has to be added here on purpose.
STRATEGY_KEYS = {
    "top": {"params", "split", "periods", "holdings"},
    "params": {
        "signal", "lookback_months", "skip_months", "vol_filter_months",
        "top_pct", "max_weight", "rebalance", "cost_bps_per_side",
    },
    "split": {"is_start", "is_end", "is_days", "oos_start", "oos_end", "oos_days",
              "oos2_start", "oos2_end", "oos2_days"},
    "period": {"id", "label", "start", "end", "series", "metrics"},
    "series": {"dates", "strategy", "benchmark", "strategy_dd", "benchmark_dd"},
    "metrics": {"strategy", "benchmark"},
    "metric": {
        "total_return", "cagr", "ann_return", "ann_vol", "sharpe",
        "max_drawdown", "hit_rate", "n_days",
    },
    "holding": {"date", "period", "weights", "added", "removed"},
}


def _drawdown(nav):
    return nav / nav.cummax() - 1.0


def _round_list(values, decimals):
    return [round(float(v), decimals) for v in values]


def build_strategy() -> dict:
    import pandas as pd

    from backtest.engine import compute_metrics, equal_weight_benchmark
    from splits.loader import load_in_sample, load_out_of_sample, split_metadata

    params_is = json.loads((STRAT_DIR / "params_is.json").read_text())
    meta = split_metadata()

    periods: list[dict] = []
    holdings: list[dict] = []
    loaders = {
        "is": ("In-sample", load_in_sample),
        # The OOS result is final (run once); reading it here changes nothing.
        "oos": ("Out-of-sample", lambda: load_out_of_sample(acknowledge_lock=True)),
    }
    # The second out-of-sample window (docs/ROBUSTNESS.md, R-001), once it has run.
    second = (STRAT_DIR / "backtest_oos2.parquet").exists()
    if second:
        from splits.forward import load_second_window, window

        loaders["oos2"] = ("Second out-of-sample", lambda: (None, load_second_window(acknowledge_lock=True)))
    for pid, (label, load) in loaders.items():
        result = pd.read_parquet(STRAT_DIR / f"backtest_{pid}.parquet")
        _, close_wide = load()
        bench = equal_weight_benchmark(close_wide, start_date=result.index[0])["nav"]
        bench = bench.reindex(result.index)
        nav = result["nav"]

        periods.append({
            "id": pid,
            "label": label,
            "start": str(result.index[0].date()),
            "end": str(result.index[-1].date()),
            "series": {
                "dates": [str(d.date()) for d in result.index],
                "strategy": _round_list(nav, NAV_DECIMALS),
                "benchmark": _round_list(bench, NAV_DECIMALS),
                "strategy_dd": _round_list(_drawdown(nav), NAV_DECIMALS),
                "benchmark_dd": _round_list(_drawdown(bench), NAV_DECIMALS),
            },
            "metrics": {
                "strategy": _clean_metrics(compute_metrics(nav)),
                "benchmark": _clean_metrics(compute_metrics(bench)),
            },
        })

        positions = pd.read_parquet(STRAT_DIR / f"positions_{pid}.parquet")
        positions["date"] = pd.to_datetime(positions["date"])
        previous: set[str] = set(holdings[-1]["weights"]) if holdings else set()
        for date, group in positions.groupby("date", sort=True):
            group = group.sort_values(["weight", "ticker"], ascending=[False, True])
            weights = {t: round(float(w), WEIGHT_DECIMALS) for t, w in zip(group["ticker"], group["weight"], strict=True)}
            current = set(weights)
            holdings.append({
                "date": str(date.date()),
                "period": pid,
                "weights": weights,
                "added": sorted(current - previous) if previous else [],
                "removed": sorted(previous - current),
            })
            previous = current

    payload = {
        "params": {
            "signal": "risk-adjusted momentum",
            "lookback_months": params_is["lookback_months"],
            "skip_months": params_is["skip_months"],
            "vol_filter_months": params_is["vol_filter_months"],
            "top_pct": params_is["top_pct"],
            "max_weight": params_is["max_weight"],
            "rebalance": "monthly",
            "cost_bps_per_side": 5.0,
        },
        "split": {
            "is_start": meta["in_sample"]["start"],
            "is_end": meta["in_sample"]["end"],
            "is_days": meta["in_sample"]["n_days"],
            "oos_start": meta["out_of_sample"]["start"],
            "oos_end": meta["out_of_sample"]["end"],
            "oos_days": meta["out_of_sample"]["n_days"],
            **({"oos2_start": window()["start"], "oos2_end": window()["end"],
                "oos2_days": window()["n_days"]} if second else {}),
        },
        "periods": periods,
        "holdings": holdings,
    }
    check_strategy_payload(payload)
    return payload


def _clean_metrics(m: dict) -> dict:
    out = {}
    for k, v in m.items():
        out[k] = int(v) if k == "n_days" else round(float(v), 6)
    return out


def check_strategy_payload(payload: dict) -> None:
    """Raise ValueError if the payload holds anything beyond derived results."""

    def keys_ok(obj, allowed, where):
        extra = set(obj) - STRATEGY_KEYS[allowed]
        if extra:
            raise ValueError(f"strategy.json: unexpected keys at {where}: {sorted(extra)}")

    keys_ok(payload, "top", "top level")
    keys_ok(payload["params"], "params", "params")
    keys_ok(payload["split"], "split", "split")
    for p in payload["periods"]:
        keys_ok(p, "period", f"period {p.get('id')}")
        keys_ok(p["series"], "series", f"period {p['id']} series")
        keys_ok(p["metrics"], "metrics", f"period {p['id']} metrics")
        for side in p["metrics"].values():
            keys_ok(side, "metric", f"period {p['id']} metrics")
        n = len(p["series"]["dates"])
        for name, values in p["series"].items():
            if len(values) != n:
                raise ValueError(f"strategy.json: series {name} has {len(values)} values, expected {n}")
        # NAV starts near 1 and drawdowns are non-positive fractions: a price
        # series slipped in by mistake would fail one of these.
        for name in ("strategy", "benchmark"):
            if not 0.5 < p["series"][name][0] < 1.5:
                raise ValueError(f"strategy.json: {name} NAV does not start near 1")
        for name in ("strategy_dd", "benchmark_dd"):
            if any(v > 0 or v < -1 for v in p["series"][name]):
                raise ValueError(f"strategy.json: {name} is not a drawdown series")
    for h in payload["holdings"]:
        keys_ok(h, "holding", f"holding {h.get('date')}")
        total = sum(h["weights"].values())
        if not all(0 < w <= 1 for w in h["weights"].values()) or total > 1.0 + 1e-6:
            raise ValueError(f"strategy.json: holding {h['date']} weights are not portfolio weights")


# --------------------------------------------------------------------------
# Robustness (docs/ROBUSTNESS.md)
# --------------------------------------------------------------------------

ROBUSTNESS_COSTS = [0, 5, 10, 20, 30, 50]      # bps per side
ROBUSTNESS_WINDOWS = {"is": "In-sample", "oos": "Out-of-sample",
                      "oos2": "Second out-of-sample", "oos_both": "Both out-of-sample windows"}
ROBUSTNESS_KEYS = {
    "top": {"windows", "deflated", "costs", "momentum"},
    "window": {"id", "label", "days", "sharpe", "ci", "bootstrap_ci", "psr", "min_track_record_years"},
    "deflated": {"window", "sharpe", "n_trials", "threshold", "dsr"},
    "costs": {"bps", "assumed_bps", "total_return", "breakeven_bps"},
    "momentum": {"start", "end", "factor_return", "strategy_return"},
}
FACTOR_DIR = ROOT / "data" / "factors"


def build_robustness() -> dict:
    """Significance (R-002) and cost sensitivity (R-003) of every window."""
    import pandas as pd

    from attribution.factors import load_factors
    from backtest import costs as bc
    from backtest import significance as sg
    from splits.forward import load_second_window
    from splits.loader import load_in_sample, load_out_of_sample

    panels = {
        "is": load_in_sample()[1],
        "oos": load_out_of_sample(acknowledge_lock=True)[1],
        "oos2": load_second_window(acknowledge_lock=True),
    }
    positions = {}
    for w in panels:
        pos = pd.read_parquet(STRAT_DIR / f"positions_{w}.parquet")
        pos["date"] = pd.to_datetime(pos["date"])
        positions[w] = pos

    cache: dict[tuple[str, float], pd.Series] = {}

    def returns(w: str, bps: float) -> pd.Series:
        if w == "oos_both":
            return pd.concat([returns("oos", bps), returns("oos2", bps)])
        if (w, bps) not in cache:
            cache[(w, bps)] = bc.returns_at(positions[w], panels[w], bps)
        return cache[(w, bps)]

    assumed = 5.0
    for w in panels:   # the stored backtests are reproduced at the assumed cost
        stored = pd.read_parquet(STRAT_DIR / f"backtest_{w}.parquet")["nav"].pct_change().dropna()
        if (returns(w, assumed) - stored).abs().max() > 1e-12:
            raise ValueError(f"{w}: rerun at {assumed} bps does not match the stored backtest")

    windows = []
    for w, label in ROBUSTNESS_WINDOWS.items():
        s = sg.summary(returns(w, assumed))
        trl = s["min_track_record_days"]
        windows.append({
            "id": w, "label": label, "days": s["days"], "sharpe": round(s["sharpe"], 4),
            "ci": [round(x, 4) for x in s["ci"]], "bootstrap_ci": [round(x, 4) for x in s["bootstrap_ci"]],
            "psr": round(s["psr"], 4),
            "min_track_record_years": None if trl == float("inf") else round(trl / 252, 2),
        })

    sweep = json.loads((SITE_DATA / "sweep.json").read_text())
    trials = [c["sharpe"] for row in sweep["cells"] for c in row]
    d = sg.deflated_sharpe(returns("is", assumed), trials)

    curves = bc.sensitivity({w: partial(returns, w) for w in ROBUSTNESS_WINDOWS}, ROBUSTNESS_COSTS)
    breakeven: dict[str, float | None] = {}
    def total_at(w: str, bps: float) -> float:
        return bc.total_return(returns(w, bps))

    for w in ROBUSTNESS_WINDOWS:
        b = bc.breakeven_cost(partial(total_at, w))
        breakeven[w] = None if b is None else round(b, 1)

    # The momentum factor over the second window, up to the factor data's end.
    factors, _ = load_factors(FACTOR_DIR)
    r2 = returns("oos2", assumed)
    end = min(r2.index[-1], factors.index[-1])
    mom = factors.loc[r2.index[0]:end, "MOM"]
    return {
        "windows": windows,
        "deflated": {"window": "is", "sharpe": round(sg.moments(returns("is", assumed))["sr"] * sg.ANNUAL, 4),
                     "n_trials": d["n_trials"], "threshold": round(d["threshold"], 4), "dsr": round(d["dsr"], 4)},
        "costs": {"bps": ROBUSTNESS_COSTS, "assumed_bps": assumed,
                  "total_return": {w: [round(x, 5) for x in v] for w, v in curves.items()},
                  "breakeven_bps": breakeven},
        "momentum": {"start": str(mom.index[0].date()), "end": str(end.date()),
                     "factor_return": round(float((1 + mom).prod() - 1), 5),
                     "strategy_return": round(bc.total_return(r2.loc[:end]), 5)},
    }


def check_robustness_payload(payload: dict) -> None:
    """Raise ValueError unless the payload holds exactly the allowed fields."""

    def exact(obj, block, where):
        if set(obj) != ROBUSTNESS_KEYS[block]:
            raise ValueError(f"robustness.json: {where} must have exactly {sorted(ROBUSTNESS_KEYS[block])}")

    exact(payload, "top", "top level")
    for w in payload["windows"]:
        exact(w, "window", f"window {w.get('id')}")
        if not w["ci"][0] <= w["sharpe"] <= w["ci"][1] or not 0 <= w["psr"] <= 1:
            raise ValueError(f"robustness.json: window {w['id']} has an inconsistent interval or PSR")
    if [w["id"] for w in payload["windows"]] != list(ROBUSTNESS_WINDOWS):
        raise ValueError("robustness.json: windows out of order or missing")
    exact(payload["deflated"], "deflated", "deflated")
    if not 0 <= payload["deflated"]["dsr"] <= 1:
        raise ValueError("robustness.json: DSR outside [0, 1]")
    c = payload["costs"]
    exact(c, "costs", "costs")
    if c["assumed_bps"] not in c["bps"]:
        raise ValueError("robustness.json: the assumed cost is not on the grid")
    for w, v in c["total_return"].items():
        if len(v) != len(c["bps"]) or any(b > a + 1e-12 for a, b in zip(v, v[1:], strict=False)):
            raise ValueError(f"robustness.json: {w} returns must fall as the cost rises")
    if set(c["total_return"]) != set(ROBUSTNESS_WINDOWS) or set(c["breakeven_bps"]) != set(ROBUSTNESS_WINDOWS):
        raise ValueError("robustness.json: cost figures do not cover every window")
    exact(payload["momentum"], "momentum", "momentum")


# --------------------------------------------------------------------------
# Engine benchmarks
# --------------------------------------------------------------------------

ENGINE_STEPS = [
    # (id, label, detail, how to find the row in BENCHMARKS.md)
    ("baseline", "Baseline", "std::map levels, std::list queues", lambda c, i: "baseline" in i),
    ("o1", "O1", "Pooled order nodes, index-linked FIFO", lambda c, i: "· O1" in c),
    ("o2", "O2", "Tick-indexed price-level array", lambda c, i: "· O2" in c),
    ("o3", "O3", "Flat open-addressing order-id index", lambda c, i: "· O3" in c),
    # O4 is reported from the confirmation run of the committed code.
    ("o4", "O4", "Caller-owned trade buffer", lambda c, i: "final" in c),
]


def _number(cell: str) -> float:
    """'47.43 · 47.68' -> mean of the sessions; '83–84 ns' -> upper bound."""
    cell = cell.replace("*", "").replace("ns", "").strip()
    if "·" in cell:
        parts = [float(x) for x in cell.split("·")]
        return round(sum(parts) / len(parts), 2)
    if "–" in cell:
        return float(cell.split("–")[1])
    return float(cell)


def parse_benchmark_rows(text: str) -> list[dict]:
    """Rows of the Results table in docs/cpp/BENCHMARKS.md."""
    section = text.split("## Results", 1)[1].split("###", 1)[0]
    rows = []
    for line in section.splitlines():
        if not line.startswith("| 20"):
            continue
        cells = [c.strip() for c in line.strip("|").split("|")]
        rows.append({
            "commit": cells[1],
            "impl": cells[2],
            "mops": _number(cells[3]),
            "p50": _number(cells[4]),
            "p99": _number(cells[5]),
            "p999": _number(cells[6]),
        })
    return rows


def build_engine() -> dict:
    text = BENCHMARKS_MD.read_text()
    rows = parse_benchmark_rows(text)
    steps = []
    for sid, label, detail, match in ENGINE_STEPS:
        found = [r for r in rows if match(r["commit"], r["impl"])]
        if len(found) != 1:
            raise ValueError(f"BENCHMARKS.md: expected one row for {sid}, found {len(found)}")
        r = found[0]
        steps.append({"id": sid, "label": label, "detail": detail,
                      "mops": r["mops"], "p99": r["p99"], "p999": r["p999"]})

    final = [r for r in rows if "final" in r["commit"]]
    if len(final) != 1:
        raise ValueError("BENCHMARKS.md: expected one 'final' row")
    heap = re.search(r"Heap allocation in the hot path \| ([\d.]+)% of samples \| ([\d.]+)%", text)
    clock = re.search(r"advances in steps of \*\*([\d.]+) ns\*\*", text)
    if not heap or not clock:
        raise ValueError("BENCHMARKS.md: summary or clock note not found")

    baseline = steps[0]
    return {
        "steps": steps,
        "final": {
            "mops": final[0]["mops"],
            "p99": final[0]["p99"],
            "p999": final[0]["p999"],
            "baseline_mops": baseline["mops"],
            "baseline_p99": baseline["p99"],
            "baseline_p999": baseline["p999"],
        },
        "heap_share": {"baseline": float(heap.group(1)), "final": float(heap.group(2))},
        "clock_step_ns": float(clock.group(1)),
    }


# --------------------------------------------------------------------------
# Real exchange data (NASDAQ ITCH)
# --------------------------------------------------------------------------

DECISIONS_MD = ROOT / "docs" / "cpp" / "DECISIONS.md"

# Every key itch.json may contain. The raw feed is kept local (D-017); the
# site carries whole-day aggregates only, nothing per instrument or per order.
ITCH_KEYS = {"day", "messages", "instruments", "peak_orders", "default_window",
             "books", "latency", "queue", "checks", "days", "cores"}
ITCH_CORES_KEYS = {"books_alone", "verified_instruments"}
ITCH_CORE_ROW_KEYS = {"threads", "seconds", "speedup"}
ITCH_BOOK_KEYS = {"book", "window", "seconds", "mops", "ns"}
ITCH_LATENCY_KEYS = {"columns", "percentiles", "rows"}
ITCH_LATENCY_ROW_KEYS = {"message", "count_m", "values"}
ITCH_QUEUE_KEYS = {"session", "executions", "first_pct", "behind", "below"}
ITCH_CHECK_KEYS = {"checkpoints", "comparisons", "differences"}
ITCH_DAY_KEYS = {"day", "messages", "books", "peak_orders", "first_pct", "comparisons", "differences", "speedup"}


def _int(cell: str) -> int:
    return int(cell.replace("*", "").replace(",", "").strip())


def _table_rows(block: str, prefix: str) -> list[list[str]]:
    return [[c.strip() for c in line.strip().strip("|").split("|")]
            for line in block.splitlines() if line.startswith(prefix)]


def _between(text: str, start: str, end: str) -> str:
    i = text.find(start)
    j = text.find(end, i + len(start)) if i >= 0 else -1
    if i < 0 or j < 0:
        raise ValueError(f"record section not found: {start!r} .. {end!r}")
    return text[i:j]


def build_itch() -> dict:
    bench = _between(BENCHMARKS_MD.read_text(), "## On the real day (NASDAQ ITCH)", "\n## ")
    decisions = DECISIONS_MD.read_text()

    m = re.search(r"([\d,]+)\s+book messages that the replay \(D-020\) applies across\s+([\d,]+)\s+"
                  r"instruments, with up to\s+([\d,]+)\s+orders", bench)
    if not m:
        raise ValueError("BENCHMARKS.md: real-day summary sentence not found")
    messages, instruments, peak = (_int(g) for g in m.groups())

    books = []
    for c in _table_rows(_between(bench, "**Session 1", "**Session 2"), "| `"):
        name = c[0].strip("`")
        books.append({
            "book": name,
            "window": None if c[1] == "—" else _int(c[1]),
            "seconds": float(c[2].replace("*", "").replace("s", "").strip()),
            "mops": float(c[4].replace("*", "")),
            "ns": float(c[5].replace("*", "")),
        })
    if [b["book"] for b in books].count("MapOrderBook") != 1 or len(books) < 3:
        raise ValueError("BENCHMARKS.md: session 1 table not found")

    lat = _between(bench, "**Latency per message (ns).**", "**What the latency says.**")
    head = _table_rows(lat, "| Message")
    if len(head) != 1:
        raise ValueError("BENCHMARKS.md: latency table header not found")
    columns = [re.sub(r"\s+p50.*$", "", h).replace("`", "") for h in head[0][1:]]
    rows: list[dict[str, Any]] = []
    for c in _table_rows(lat, "| ")[1:]:
        mm = re.match(r"(.+) \(([\d.]+) M\)", c[0])
        if not mm:
            continue
        values = [[_int(v) for v in cell.split("·")] for cell in c[1:]]
        rows.append({"message": mm.group(1), "count_m": float(mm.group(2)), "values": values})
    if len(rows) != 6 or any(len(v) != 4 for r in rows for v in r["values"]):
        raise ValueError("BENCHMARKS.md: latency table rows not as expected")

    d021 = _between(decisions, "## D-021", "## D-022")
    queue = []
    for c in _table_rows(d021, "| "):
        if c[0] in ("Before market hours", "Market hours", "After hours"):
            queue.append({"session": c[0], "executions": _int(c[1]),
                          "first_pct": float(c[2].rstrip("%")), "behind": _int(c[3]), "below": _int(c[4])})
    if len(queue) != 3:
        raise ValueError("DECISIONS.md: D-021 results table not found")
    chk = re.search(r"(\d+) checkpoints, ([\d,]+) book comparisons,\s+no difference", d021)
    if not chk:
        raise ValueError("DECISIONS.md: D-021 book comparison not found")

    window = re.search(r"## D-022 · The window size, chosen on the real day: ([\d,]+) levels", decisions)
    if not window:
        raise ValueError("DECISIONS.md: D-022 not found")

    days = []
    for c in _table_rows(_between(BENCHMARKS_MD.read_text(), "## Across twenty NASDAQ days", "\n## "), "| 20"):
        days.append({"day": c[0], "messages": _int(c[1]), "books": _int(c[2]), "peak_orders": _int(c[3]),
                     "first_pct": float(c[4].rstrip("%")), "comparisons": _int(c[5]), "differences": _int(c[6]),
                     "speedup": float(c[9].rstrip("×"))})
    if len(days) < 2 or days[0]["day"] != "2019-01-30" or days[0]["messages"] != messages:
        raise ValueError("BENCHMARKS.md: twenty-day table not found or does not match the real day")

    cores_md = _between(BENCHMARKS_MD.read_text(), "## On several cores", "\n## ")
    cores = []
    for c in _table_rows(_between(cores_md, "**Books alone**", "**Whole day**"), "| "):
        if not re.fullmatch(r"\d+", c[0]):
            continue
        cores.append({"threads": int(c[0]), "seconds": float(c[1]),
                      "speedup": float(c[3].replace("*", "").rstrip("×"))})
    if [r["threads"] for r in cores] != [1, 2, 4, 8] or cores[0]["speedup"] != 1.0:
        raise ValueError("BENCHMARKS.md: books-alone table on several cores not found")
    ver = re.search(r"matched the single-threaded replay on every one\s+of the day's ([\d,]+) instruments", cores_md)
    if not ver or _int(ver.group(1)) != instruments:
        raise ValueError("BENCHMARKS.md: the several-cores check against one thread not found")

    payload = {
        "day": "2019-01-30",
        "messages": messages,
        "instruments": instruments,
        "peak_orders": peak,
        "default_window": _int(window.group(1)),
        "books": books,
        "latency": {"columns": columns, "percentiles": ["p50", "p99", "p99.9", "p99.99"], "rows": rows},
        "queue": queue,
        "checks": {"checkpoints": int(chk.group(1)), "comparisons": _int(chk.group(2)), "differences": 0},
        "days": days,
        "cores": {"books_alone": cores, "verified_instruments": _int(ver.group(1))},
    }
    check_itch_payload(payload)
    return payload


def check_itch_payload(payload: dict) -> None:
    """Whole-day aggregates only: a fixed set of fields, no per-instrument data."""
    def keys_ok(obj, allowed, where):
        extra = set(obj) - allowed
        if extra:
            raise ValueError(f"itch.json: unexpected keys at {where}: {sorted(extra)}")

    keys_ok(payload, ITCH_KEYS, "top level")
    for b in payload["books"]:
        keys_ok(b, ITCH_BOOK_KEYS, "books")
    keys_ok(payload["latency"], ITCH_LATENCY_KEYS, "latency")
    for r in payload["latency"]["rows"]:
        keys_ok(r, ITCH_LATENCY_ROW_KEYS, "latency rows")
    for q in payload["queue"]:
        keys_ok(q, ITCH_QUEUE_KEYS, "queue")
        if not 0 <= q["first_pct"] <= 100:
            raise ValueError("itch.json: queue share is not a percentage")
    keys_ok(payload["checks"], ITCH_CHECK_KEYS, "checks")
    for d in payload.get("days", []):
        keys_ok(d, ITCH_DAY_KEYS, "days")
        if not 0 <= d["first_pct"] <= 100:
            raise ValueError("itch.json: a day's queue share is not a percentage")
    if "cores" in payload:
        keys_ok(payload["cores"], ITCH_CORES_KEYS, "cores")
        for r in payload["cores"]["books_alone"]:
            keys_ok(r, ITCH_CORE_ROW_KEYS, "cores rows")
    if payload["default_window"] not in [b["window"] for b in payload["books"]]:
        raise ValueError("itch.json: the default window has no timing")


# --------------------------------------------------------------------------
# Engineering
# --------------------------------------------------------------------------

def _mutation_score(path: Path, run: str) -> list[int]:
    """'Score: X/Y' of one mutation run in a testing record, e.g. run="Run 3"."""
    text = path.read_text()
    start = text.find(f"**{run} —")
    m = re.search(r"\*\*Score: (\d+)/(\d+)", text[start:]) if start >= 0 else None
    if not m:
        raise ValueError(f"{path}: no mutation score found for {run}")
    return [int(m.group(1)), int(m.group(2))]


def _pytest_count(marker: str | None) -> int:
    cmd = [sys.executable, "-m", "pytest", "--collect-only", "-q", "-p", "no:cacheprovider"]
    if marker:
        cmd += ["-m", marker]
    out = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, check=True).stdout
    return sum(1 for line in out.splitlines() if "::" in line)


def _gtest_count(binary: Path) -> int:
    out = subprocess.run([str(binary), "--gtest_list_tests"], capture_output=True, text=True, check=True).stdout
    return sum(1 for line in out.splitlines() if line.startswith("  ") and line.strip())


def build_engineering(gtest_bin: Path) -> dict:
    if not gtest_bin.exists():
        raise SystemExit(f"{gtest_bin} not found: build the C++ tests first (see README).")
    return {
        "python_tests": {
            "unit": _pytest_count("not integration"),
            "integration": _pytest_count("integration"),
        },
        "cpp_tests": _gtest_count(gtest_bin),
        "mutation": {
            # The runs that cover the pipeline and the optimized engine.
            "python": _mutation_score(PY_TESTING_MD, PY_MUTATION_RUN),
            "cpp": _mutation_score(CPP_TESTING_MD, CPP_MUTATION_RUN),
        },
    }


# --------------------------------------------------------------------------

def _checked(payload: dict, check) -> dict:
    check(payload)
    return payload


def write_json(name: str, payload: dict) -> Path:
    SITE_DATA.mkdir(parents=True, exist_ok=True)
    path = SITE_DATA / name
    path.write_text(json.dumps(payload, indent=1, ensure_ascii=False) + "\n")
    return path


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--only", choices=["strategy", "robustness", "engine", "itch", "engineering"], action="append")
    parser.add_argument("--gtest-bin", type=Path, default=GTEST_BIN)
    args = parser.parse_args()
    targets = args.only or ["strategy", "robustness", "engine", "itch", "engineering"]

    builders = {
        "strategy": build_strategy,
        "robustness": lambda: _checked(build_robustness(), check_robustness_payload),
        "engine": build_engine,
        "itch": build_itch,
        "engineering": lambda: build_engineering(args.gtest_bin),
    }
    for name in targets:
        path = write_json(f"{name}.json", builders[name]())
        print(f"wrote {path.relative_to(ROOT)} ({path.stat().st_size:,} bytes)")


if __name__ == "__main__":
    main()
