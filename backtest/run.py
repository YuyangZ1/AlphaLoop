"""
Driver for the backtest.

Two modes:

  Default (IS):   loads positions_is.parquet + IS price panel, runs the
                  backtest with 5 bps per side, writes results to
                  data/strategy/backtest_is.parquet, prints a summary
                  with an equal-weight benchmark side-by-side.

  --oos:          loads positions_oos.parquet + OOS price panel (via the
                  acknowledge_lock loader), runs the same backtest, writes
                  data/strategy/backtest_oos.parquet. This is the
                  one-shot final test — do not iterate on the result.

Usage:
    python -m backtest.run
    python -m backtest.run --oos
    python -m backtest.run --cost-bps 10        # try a stiffer cost
"""

from __future__ import annotations

import argparse
from pathlib import Path

import pandas as pd

from backtest.engine import (
    compute_metrics,
    equal_weight_benchmark,
    format_metrics,
    run_backtest,
)
from splits.loader import load_in_sample, load_out_of_sample

ROOT = Path(__file__).resolve().parent.parent
STRAT_DIR = ROOT / "data" / "strategy"


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--oos", action="store_true", help="run the OOS backtest")
    parser.add_argument(
        "--cost-bps",
        type=float,
        default=5.0,
        help="transaction cost in basis points per side (default 5)",
    )
    args = parser.parse_args()

    if args.oos:
        positions_path = STRAT_DIR / "positions_oos.parquet"
        results_path = STRAT_DIR / "backtest_oos.parquet"
        label = "OOS"
        if not positions_path.exists():
            raise SystemExit(
                f"{positions_path} not found. "
                "Run `python -m strategy.run --oos` first."
            )
        _, close_wide = load_out_of_sample(acknowledge_lock=True)
    else:
        positions_path = STRAT_DIR / "positions_is.parquet"
        results_path = STRAT_DIR / "backtest_is.parquet"
        label = "IS"
        if not positions_path.exists():
            raise SystemExit(
                f"{positions_path} not found. Run `python -m strategy.run` first."
            )
        _, close_wide = load_in_sample()

    positions = pd.read_parquet(positions_path)
    positions["date"] = pd.to_datetime(positions["date"])

    print(f"\nRunning {label} backtest with {args.cost_bps:.1f} bps/side cost...")
    result = run_backtest(
        positions=positions,
        close_wide=close_wide,
        cost_bps_per_side=args.cost_bps,
    )
    result.to_parquet(results_path)
    print(f"  wrote {results_path}  ({len(result):,} daily rows)")

    # Strategy metrics
    strat_m = compute_metrics(result["nav"])

    # Benchmark: equal-weighted cross-section over the same window
    bench = equal_weight_benchmark(close_wide, start_date=result.index[0])
    bench_m = compute_metrics(bench["nav"])

    print("\n=== Performance ===")
    print(format_metrics(f"{label} strategy", strat_m))
    print(format_metrics(f"{label} EW benchmark", bench_m))

    excess = strat_m["ann_return"] - bench_m["ann_return"]
    print(f"\nExcess annualised return vs EW benchmark: {excess:+.2%}")

    # Cost diagnostics
    total_cost = float(result["cost"].sum())
    n_rebal = int((result["cost"] > 0).sum())
    print(
        f"Total trading cost over the window: {total_cost:.4f} "
        f"({n_rebal} rebalances, avg {total_cost / max(n_rebal, 1):.4f}/rebal)"
    )

    # Quick NAV trajectory
    print("\n=== NAV trajectory (every 10 days) ===")
    sample = result.iloc[:: max(1, len(result) // 10)][["nav", "n_positions"]]
    sample = sample.assign(bench_nav=bench.loc[sample.index, "nav"])
    print(sample.to_string(float_format=lambda x: f"{x:.4f}"))


if __name__ == "__main__":
    main()
