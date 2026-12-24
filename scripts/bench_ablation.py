"""
Where the backtest kernel's speed-up comes from: an ablation.

    python -m scripts.bench_ablation grid        # the 96-set sweep, every variant
    python -m scripts.bench_ablation scaling     # time against window length
    python -m scripts.bench_ablation precision   # running-sum variance vs exact

The first comparison (pandas reference against the C++ kernel, 260x on
2026-12-06) changed three things at once: the language, how a rolling window
is computed, and which days are computed. `grid` separates them. Each
variant runs the whole pipeline (signal, portfolio, daily NAV, metrics) for
every set of the in-sample sweep grid:

    A        pandas reference, as written (rolling windows on every day,
             Python loops for the portfolio and the NAV)
    pandas-prefix-all
             the reference with one change: windows from running sums
             (cumsum differences) instead of rolling; portfolio and NAV are
             the reference's code. A -> this isolates the window method in
             pandas; this -> numpy-prefix-all isolates the language
    numpy    four variants: window "direct" (each window summed from its
             returns) or "prefix" (a difference of running sums), on every
             day or on month-ends only; vectorized portfolio and NAV
    C++      the same four variants; prefix + month-ends is the production
             kernel

Rules:
  - Agreement first. Before anything is timed, every variant runs every set
    and must give the reference's picks exactly and its NAV to 1e-12;
    otherwise the script stops.
  - Same work. One thread (thread variables set before numpy loads), the same
    panel, the whole pipeline per set, no reuse between sets. Work that does
    not depend on the parameters (returns, running sums) is done once per
    panel, timed separately as "prep", and kept out of the per-set time.
  - Interleaved. One untimed warm-up round, then --rounds rounds; each round
    runs every variant once, in a rotated order. Reported: the median over
    rounds, and the range.

Needs the local research data and a built kernel (scripts/build_kernel.sh).
"""

from __future__ import annotations

import os

for _var in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS",
             "VECLIB_MAXIMUM_THREADS", "NUMEXPR_NUM_THREADS"):
    os.environ.setdefault(_var, "1")

import argparse  # noqa: E402
import contextlib  # noqa: E402
import json  # noqa: E402
import platform  # noqa: E402
import statistics  # noqa: E402
import sys  # noqa: E402
import time  # noqa: E402
from fractions import Fraction  # noqa: E402
from typing import Any  # noqa: E402

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

from backtest import kernel  # noqa: E402
from backtest import vectorized as V  # noqa: E402
from backtest.engine import compute_metrics, run_backtest  # noqa: E402
from scripts.bench_kernel import cpu_name  # noqa: E402
from scripts.sweep_backtest import grid_from_base, load_in_sample_panel  # noqa: E402
from strategy.portfolio import build_positions  # noqa: E402
from strategy.signal import compute_filter_volatility, compute_risk_adjusted_momentum  # noqa: E402

COST_BPS = 5.0
NAV_RTOL = 1e-12
STAGES = ("signal", "portfolio", "nav")

# (key, language, window, every_day). A is the reference as written.
VARIANTS = [
    ("A", "pandas", "rolling", True),
    ("pandas-prefix-all", "pandas", "prefix", True),
    ("numpy-direct-all", "numpy", "direct", True),
    ("numpy-direct-me", "numpy", "direct", False),
    ("numpy-prefix-all", "numpy", "prefix", True),
    ("numpy-prefix-me", "numpy", "prefix", False),
    ("cpp-direct-all", "cpp", "direct", True),
    ("cpp-direct-me", "cpp", "direct", False),
    ("cpp-prefix-all", "cpp", "prefix", True),
    ("cpp-prefix-me", "cpp", "prefix", False),
]


def _q(p: dict) -> dict:
    return dict(V.PARAM_DEFAULTS, **{k: p[k] for k in V.PARAM_DEFAULTS if k in p})


# ---- The reference, timed by stage -------------------------------------------------

def reference_run(close: pd.DataFrame, p: dict, running: V.PandasRunning | None = None):
    """The reference pipeline; with `running`, its signals come from running
    sums (pandas-prefix-all) and everything after them is unchanged."""
    q = _q(p)
    t0 = time.perf_counter()
    if running is None:
        sig = compute_risk_adjusted_momentum(close, q["lookback_months"], q["skip_months"])
        vol = compute_filter_volatility(close, q["vol_filter_months"])
    else:
        sig, vol = V.pandas_prefix_signals(running, q)
    t1 = time.perf_counter()
    pos = build_positions(sig, vol, top_pct=q["top_pct"], vol_filter_pct=q["vol_filter_pct"],
                          max_weight=q["max_weight"], min_universe_size=q["min_universe_size"])
    t2 = time.perf_counter()
    bt = run_backtest(pos, close, COST_BPS)
    metrics = compute_metrics(bt["nav"])
    t3 = time.perf_counter()
    return pos, bt, metrics, (t1 - t0, t2 - t1, t3 - t2)


# ---- Agreement ------------------------------------------------------------------

def check_agreement(close: pd.DataFrame, grid: list[dict]) -> dict:
    """Every variant on every set against the reference. Stops on a difference."""
    np_panel = V.prepare(close, prefix=True)
    pd_running = V.prepare_pandas(close)
    k = kernel._require()
    k_panel = kernel.make_panel(close)
    out = {"sets": len(grid), "variants": len(VARIANTS) - 1, "rebalances": 0,
           "position_rows": 0, "pick_mismatches": 0, "max_nav_rel_diff": 0.0}
    for p in grid:
        rpos, rbt, _, _ = reference_run(close, p)
        ref = list(zip(pd.to_datetime(rpos["date"]), rpos["ticker"], rpos["weight"], strict=True))
        out["rebalances"] += rpos["date"].nunique()
        out["position_rows"] += len(rpos)
        for key, lang, window, every_day in VARIANTS[1:]:
            if lang == "pandas":
                pos, bt, _, _ = reference_run(close, p, pd_running)
                got = list(zip(pd.to_datetime(pos["date"]), pos["ticker"], pos["weight"], strict=True))
                nav = bt["nav"].to_numpy()
            elif lang == "numpy":
                pos, bt = V.run_pipeline(close, p, COST_BPS, window=window, every_day=every_day,
                                         panel=np_panel)
                got = list(zip(pos["date"], pos["ticker"], pos["weight"], strict=True))
                nav = bt["nav"].to_numpy()
            else:
                r = k.run_variant(k_panel, kernel.make_params(p), COST_BPS, window, every_day)
                got = [(close.index[d], close.columns[a], w) for d, w, assets in r["positions"]
                       for a in assets]
                nav = r["daily"]["nav"]
            if got != ref or len(nav) != len(rbt):
                out["pick_mismatches"] += 1
                raise SystemExit(f"{key} differs from the reference on {p}")
            rel = float(np.max(np.abs(nav - rbt["nav"].to_numpy()) / rbt["nav"].to_numpy()))
            out["max_nav_rel_diff"] = max(out["max_nav_rel_diff"], rel)
            if rel > NAV_RTOL:
                raise SystemExit(f"{key}: NAV differs by {rel:.1e} on {p}")
    return out


# ---- Timing ---------------------------------------------------------------------

def time_variant(key, lang, window, every_day, close, grid, np_panels, k_panel, k_params):
    """One pass over the grid: (wall seconds, per-set stage seconds summed)."""
    stages = np.zeros(3)
    t = time.perf_counter()
    if lang == "pandas":
        running = np_panels["pandas"] if window == "prefix" else None
        for p in grid:
            stages += reference_run(close, p, running)[3]
    elif lang == "numpy":
        panel = np_panels[window]
        for p in grid:
            stages += V.run_timed(panel, p, COST_BPS, window=window, every_day=every_day)[1]
    else:
        _, times = kernel._require().sweep_timed(k_panel, k_params, COST_BPS, window, every_day)
        stages += times.sum(axis=0) / 1e9
    return time.perf_counter() - t, stages


def time_prep(close: pd.DataFrame, rounds: int) -> dict:
    """Per-panel work, outside the per-set times."""
    out = {}
    for name, fn in (
        # The reference recomputes its returns inside every set (part of A's
        # time); this is that work alone, for comparison.
        ("pandas-returns", lambda: (np.log(close).diff(), close.pct_change(fill_method=None))),
        ("pandas-prefix", lambda: V.prepare_pandas(close)),
        ("numpy-direct", lambda: V.prepare(close, prefix=False)),
        ("numpy-prefix", lambda: V.prepare(close, prefix=True)),
        ("cpp", lambda: kernel.make_panel(close)),
    ):
        fn()
        ts = []
        for _ in range(rounds):
            t = time.perf_counter()
            fn()
            ts.append(time.perf_counter() - t)
        out[name] = statistics.median(ts) * 1e3
    return out


def run_grid(rounds: int) -> dict:
    with contextlib.redirect_stdout(sys.stderr):
        close, base = load_in_sample_panel()
    grid = grid_from_base(base)
    print(f"panel {close.shape[0]} days x {close.shape[1]} tickers, {len(grid)} sets", file=sys.stderr)

    print("checking every variant against the reference ...", file=sys.stderr)
    agreement = check_agreement(close, grid)
    print(f"  agreement: {agreement}", file=sys.stderr)

    np_panels = {"direct": V.prepare(close, prefix=False), "prefix": V.prepare(close, prefix=True),
                 "pandas": V.prepare_pandas(close)}
    k_panel = kernel.make_panel(close)
    k_params = [kernel.make_params(p) for p in grid]
    walls: dict[str, list[float]] = {v[0]: [] for v in VARIANTS}
    stage_runs: dict[str, list] = {v[0]: [] for v in VARIANTS}
    for rnd in range(rounds + 1):  # round 0 is the warm-up
        order = VARIANTS[rnd % len(VARIANTS):] + VARIANTS[:rnd % len(VARIANTS)]
        for v in order:
            wall, stages = time_variant(*v, close, grid, np_panels, k_panel, k_params)
            if rnd > 0:
                walls[v[0]].append(wall)
                stage_runs[v[0]].append(stages)
        if rnd > 0:
            print(f"  round {rnd}/{rounds} done", file=sys.stderr)

    n = len(grid)
    results = {}
    for key, lang, window, every_day in VARIANTS:
        w = walls[key]
        st = np.median(np.array(stage_runs[key]), axis=0) / n
        results[key] = {
            "language": lang, "window": window, "every_day": every_day,
            "grid_ms": round(statistics.median(w) * 1e3, 2),
            "grid_ms_range": [round(min(w) * 1e3, 2), round(max(w) * 1e3, 2)],
            "ms_per_set": round(statistics.median(w) * 1e3 / n, 4),
            "stage_ms_per_set": {s: round(float(x) * 1e3, 4) for s, x in zip(STAGES, st, strict=True)},
        }
    return {
        "panel": {"days": int(close.shape[0]), "tickers": int(close.shape[1]), "sets": n},
        "rounds": rounds,
        "agreement": agreement,
        "prep_ms": {k: round(v, 3) for k, v in time_prep(close, rounds).items()},
        "variants": results,
        "machine": machine(),
    }


def machine() -> dict:
    return {"cpu": cpu_name(), "python": platform.python_version(), "numpy": np.__version__,
            "pandas": pd.__version__, "threads": os.environ.get("OMP_NUM_THREADS")}


# ---- Scaling with the window length --------------------------------------------------

def synthetic_panel(days: int, assets: int, seed: int = 0) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    rets = rng.normal(0.0004, 0.02, (days, assets))
    dates = pd.bdate_range("2010-01-04", periods=days)
    return pd.DataFrame(50 * np.exp(np.cumsum(rets, axis=0)), index=dates,
                        columns=[f"S{i:04d}" for i in range(assets)])


def run_scaling(rounds: int, days: int = 2520, assets: int = 500) -> dict:
    """Signal-stage time per set against the window length.

    Lookback and filter windows both set to L months (skip 1), so a direct
    window costs about 2L, a prefix window a constant. numpy and C++ on
    month-ends only; pandas on every day, as the reference computes it, with
    rolling windows and with running sums."""
    close = synthetic_panel(days, assets)
    np_panels = {"direct": V.prepare(close, prefix=False), "prefix": V.prepare(close, prefix=True)}
    k = kernel._require()
    k_panel = kernel.make_panel(close)
    months = [1, 2, 3, 6, 9, 12, 18, 24]
    pd_running = V.prepare_pandas(close)
    out: dict[str, Any] = {"panel": {"days": days, "assets": assets,
                     "month_ends": int(np_panels["prefix"].month_end.sum())},
           "lookback_months": months, "signal_ms": {}}
    for key in ("pandas-rolling", "pandas-prefix"):
        series = []
        for m in months:
            p = dict(V.PARAM_DEFAULTS, lookback_months=m, vol_filter_months=m)
            ts = []
            for r in range(rounds + 1):
                t = time.perf_counter()
                if key == "pandas-rolling":
                    compute_risk_adjusted_momentum(close, m, int(p["skip_months"]))
                    compute_filter_volatility(close, m)
                else:
                    V.pandas_prefix_signals(pd_running, p)
                dt = time.perf_counter() - t
                if r > 0:
                    ts.append(dt)
            series.append(round(statistics.median(ts) * 1e3, 4))
        out["signal_ms"][key] = series
        print(f"  {key}: {series}", file=sys.stderr)
    for lang in ("numpy", "cpp"):
        for window in ("direct", "prefix"):
            key = f"{lang}-{window}"
            series = []
            for m in months:
                p = dict(V.PARAM_DEFAULTS, lookback_months=m, vol_filter_months=m)
                ts = []
                for r in range(rounds + 1):
                    if lang == "numpy":
                        t = time.perf_counter()
                        V.signal_rows(np_panels[window], p, window=window)
                        dt = time.perf_counter() - t
                    else:
                        _, times = k.sweep_timed(k_panel, [kernel.make_params(p)], COST_BPS, window, False)
                        dt = times[0, 0] / 1e9
                    if r > 0:
                        ts.append(dt)
                series.append(round(statistics.median(ts) * 1e3, 4))
            out["signal_ms"][key] = series
            print(f"  {key}: {series}", file=sys.stderr)
    out["machine"] = machine()
    return out


# ---- Precision of the running-sum variance --------------------------------------------

def _exact_var(x: np.ndarray) -> Fraction:
    xs = [Fraction(float(v)) for v in x]
    n = len(xs)
    mean = sum(xs, Fraction(0)) / n
    return sum(((v - mean) ** 2 for v in xs), Fraction(0)) / (n - 1)


def run_precision(window: int = 252) -> dict:
    """Relative error of three variance computations against exact rational
    arithmetic on the same doubles, for windows whose mean is k standard
    deviations, placed `position` days into the running sums.

      prefix    (sum r^2 - (sum r)^2 / n) / (n - 1) from running sums (the kernel)
      shifted   the same, with a constant subtracted from every return before
                the running sums are built (here the panel's first return)
      two-pass  mean first, then squared deviations (numpy, the direct variant)
    """
    rng = np.random.default_rng(7)
    sigma = 0.02
    rows = []
    for k_ratio in (0.0, 0.05, 1.0, 10.0, 100.0, 1000.0):
        for position in (252, 2520, 25200):
            r = k_ratio * sigma + sigma * rng.standard_normal(position + window)
            w = r[position:]
            exact = _exact_var(w)

            def rel(v, exact=exact):  # bound now; called within this iteration
                return float(abs(Fraction(float(v)) - exact) / exact)

            cs = np.concatenate([[0.0], np.cumsum(r)])
            cq = np.concatenate([[0.0], np.cumsum(r * r)])
            s, q = cs[-1] - cs[position], cq[-1] - cq[position]
            prefix = (q - s * s / window) / (window - 1)

            shift = r[0]
            rs = r - shift
            cs2 = np.concatenate([[0.0], np.cumsum(rs)])
            cq2 = np.concatenate([[0.0], np.cumsum(rs * rs)])
            s2, q2 = cs2[-1] - cs2[position], cq2[-1] - cq2[position]
            shifted = (q2 - s2 * s2 / window) / (window - 1)

            rows.append({"mean_over_sd": k_ratio, "position": position,
                         "prefix": rel(prefix), "shifted": rel(shifted),
                         "two_pass": rel(np.var(w, ddof=1))})
            print(f"  k={k_ratio:<7} pos={position:<6} prefix {rows[-1]['prefix']:.1e}  "
                  f"shifted {rows[-1]['shifted']:.1e}  two-pass {rows[-1]['two_pass']:.1e}",
                  file=sys.stderr)
    return {"window": window, "sigma": sigma, "rows": rows, "real_data": real_data_precision()}


def real_data_precision() -> dict:
    """On the in-sample panel: the largest gap between the running-sum and the
    two-pass volatilities and signals, and the mean/sd ratio of the returns."""
    with contextlib.redirect_stdout(sys.stderr):
        close, base = load_in_sample_panel()
    panel = V.prepare(close, prefix=True)
    _, sp, vp = V.signal_rows(panel, base, window="prefix")
    _, sd, vd = V.signal_rows(panel, base, window="direct")
    ok_s, ok_v = ~np.isnan(sp), ~np.isnan(vp)
    r = panel.ret[1:]
    ratio = np.abs(np.nanmean(r, axis=0)) / np.nanstd(r, axis=0, ddof=1)
    return {
        "max_rel_diff_signal": float(np.max(np.abs(sp[ok_s] - sd[ok_s]) / np.abs(sd[ok_s]))),
        "max_rel_diff_vol": float(np.max(np.abs(vp[ok_v] - vd[ok_v]) / vd[ok_v])),
        "mean_over_sd_median": float(np.nanmedian(ratio)),
        "mean_over_sd_max": float(np.nanmax(ratio)),
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("experiment", choices=("grid", "scaling", "precision"))
    ap.add_argument("--rounds", type=int, default=5)
    ap.add_argument("--out", help="write the JSON result here as well")
    args = ap.parse_args()
    if args.experiment == "grid":
        result = run_grid(args.rounds)
    elif args.experiment == "scaling":
        result = run_scaling(args.rounds)
    else:
        result = run_precision()
    text = json.dumps(result, indent=1)
    if args.out:
        with open(args.out, "w") as f:
            f.write(text + "\n")
    print(text)


if __name__ == "__main__":
    main()
