"""
Time the in-sample parameter sweep: Python reference vs the C++ kernel.

    python -m scripts.bench_kernel                 # full grid, 3 kernel runs
    python -m scripts.bench_kernel --python-sets 12

Both sides run the whole pipeline for each parameter set: signal, monthly
portfolio, daily backtest and metrics. The Python reference is timed on the
first --python-sets sets of the grid (it takes about a fifth of a second
each) and reported per set; the kernel runs the full grid. The script also
checks that both give the same Sharpe ratio on the sets timed in Python.

Needs the local research data (data/clean) and a built kernel
(scripts/build_kernel.sh).
"""

from __future__ import annotations

import argparse
import contextlib
import json
import platform
import statistics
import subprocess
import sys
import time
from pathlib import Path

import pandas as pd

from backtest import kernel
from backtest.engine import compute_metrics, run_backtest
from scripts.sweep_backtest import grid_from_base, load_in_sample_panel
from strategy.portfolio import build_positions
from strategy.signal import compute_filter_volatility, compute_risk_adjusted_momentum

ROOT = Path(__file__).resolve().parent.parent


def python_pipeline(close: pd.DataFrame, p: dict, cost_bps: float) -> dict:
    signal = compute_risk_adjusted_momentum(close, p["lookback_months"], p["skip_months"])
    vol = compute_filter_volatility(close, p["vol_filter_months"])
    pos = build_positions(
        signal, vol, top_pct=p["top_pct"], vol_filter_pct=p["vol_filter_pct"],
        max_weight=p["max_weight"], min_universe_size=p["min_universe_size"],
    )
    return compute_metrics(run_backtest(pos, close, cost_bps)["nav"])


def cpu_name() -> str:
    try:  # macOS
        out = subprocess.run(["sysctl", "-n", "machdep.cpu.brand_string"], capture_output=True, text=True, check=True)
        return out.stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return platform.processor() or platform.machine()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--python-sets", type=int, default=24)
    ap.add_argument("--runs", type=int, default=3, help="kernel sweeps; the fastest counts")
    ap.add_argument("--cost-bps", type=float, default=5.0)
    ap.add_argument("--json", action="store_true", help="print only the JSON summary")
    args = ap.parse_args()

    # The loader reports what it loaded on stdout; keep stdout to the JSON.
    with contextlib.redirect_stdout(sys.stderr if args.json else sys.stdout):
        close, base = load_in_sample_panel()
    grid = grid_from_base(base)
    py_grid = grid[: args.python_sets]

    py_times, py_sharpe = [], []
    for p in py_grid:
        t = time.perf_counter()
        py_sharpe.append(python_pipeline(close, p, args.cost_bps)["sharpe"])
        py_times.append(time.perf_counter() - t)

    sweeps = []
    for _ in range(args.runs):
        t = time.perf_counter()
        table = kernel.sweep(close, grid, args.cost_bps)
        sweeps.append(time.perf_counter() - t)
    k_sweep = min(sweeps)

    mismatch = max(abs(a - b) for a, b in zip(py_sharpe, table["sharpe"][: len(py_grid)], strict=True))
    py_per = statistics.median(py_times)
    k_per = k_sweep / len(grid)
    machine = f"{cpu_name()}, Python {platform.python_version()}"
    summary = {
        "python_ms_per_set": round(py_per * 1e3, 2),
        "kernel_ms_per_set": round(k_per * 1e3, 3),
        "grid_sets": len(grid),
        "python_sets_timed": len(py_grid),
        "machine": machine,
    }
    if args.json:
        print(json.dumps(summary))
        return
    print(f"panel {close.shape[0]} days x {close.shape[1]} tickers, grid {len(grid)} sets")
    print(f"python  {py_per * 1e3:8.1f} ms per set  (median of {len(py_grid)})")
    print(f"kernel  {k_per * 1e3:8.2f} ms per set  (full grid {k_sweep * 1e3:.0f} ms, best of {args.runs})")
    print(f"speed-up {py_per / k_per:6.0f}x   largest Sharpe difference {mismatch:.1e}")
    print(f"machine  {machine}")
    print(json.dumps(summary))


if __name__ == "__main__":
    main()
