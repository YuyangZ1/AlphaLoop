"""
Driver to build the strategy positions.

Two modes:

  Default (IS):   loads data via load_in_sample(); builds positions for
                  rebalance dates that fall inside the IS window only.
                  Writes data/strategy/positions_is.parquet.

  --oos:          loads the FULL panel via
                  load_full_panel(acknowledge_lock=True). The signal at
                  the start of OOS still needs 7 months of trailing
                  history, which spans IS — that history is treated as
                  lookback, NOT as anything tunable. Positions are then
                  restricted to OOS rebalance dates only.
                  Writes data/strategy/positions_oos.parquet.

Usage:
    python -m strategy.run
    python -m strategy.run --oos
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import pandas as pd

from splits.loader import load_full_panel, load_in_sample, split_metadata
from strategy.portfolio import build_positions
from strategy.signal import compute_filter_volatility, compute_risk_adjusted_momentum

ROOT = Path(__file__).resolve().parent.parent
STRAT_DIR = ROOT / "data" / "strategy"


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--oos", action="store_true", help="run on OOS instead of IS")
    parser.add_argument("--lookback-months", type=int, default=6)
    parser.add_argument("--skip-months", type=int, default=1)
    parser.add_argument("--vol-filter-months", type=int, default=12)
    parser.add_argument("--top-pct", type=float, default=0.20)
    parser.add_argument("--vol-filter-pct", type=float, default=0.20)
    parser.add_argument("--max-weight", type=float, default=0.02)
    parser.add_argument("--min-universe-size", type=int, default=50)
    args = parser.parse_args()

    STRAT_DIR.mkdir(parents=True, exist_ok=True)

    if args.oos:
        # OOS mode: load the full panel for signal lookback, then keep
        # only rebalance dates that fall inside the OOS window.
        _, close_wide = load_full_panel(acknowledge_lock=True)
        meta = split_metadata()
        oos_start = pd.Timestamp(meta["out_of_sample"]["start"])
        oos_end = pd.Timestamp(meta["out_of_sample"]["end"])
        date_filter_msg = f"OOS dates only: {oos_start.date()} → {oos_end.date()}"
        out_name = "positions_oos.parquet"
        params_name = "params_oos.json"
    else:
        # IS mode: load IS only; first signal naturally lands ~7 months
        # in due to the lookback requirement.
        _, close_wide = load_in_sample()
        oos_start = None
        oos_end = None
        date_filter_msg = "IS dates only"
        out_name = "positions_is.parquet"
        params_name = "params_is.json"

    print(f"\nComputing signals on a panel of shape {close_wide.shape}...")
    signal = compute_risk_adjusted_momentum(
        close_wide,
        lookback_months=args.lookback_months,
        skip_months=args.skip_months,
    )
    filter_vol = compute_filter_volatility(
        close_wide, lookback_months=args.vol_filter_months
    )
    print(f"  signal shape:     {signal.shape}")
    print(f"  filter_vol shape: {filter_vol.shape}")

    print(f"\nBuilding monthly portfolios — {date_filter_msg}")
    positions = build_positions(
        signal,
        filter_vol,
        top_pct=args.top_pct,
        vol_filter_pct=args.vol_filter_pct,
        max_weight=args.max_weight,
        min_universe_size=args.min_universe_size,
    )

    # If OOS mode, restrict positions to OOS rebalance dates only.
    if args.oos and not positions.empty:
        positions = positions[
            (positions["date"] >= oos_start) & (positions["date"] <= oos_end)
        ].copy()

    if positions.empty:
        print(
            "  No positions produced. Lookback is probably longer than the "
            "available window. Shorten the lookback or shrink "
            "min_universe_size."
        )
        return

    out_path = STRAT_DIR / out_name
    positions.to_parquet(out_path, index=False)
    print(f"  wrote {out_path}  ({len(positions):,} position rows)")

    # Persist the parameter choices alongside the positions — this is the
    # "frozen strategy spec" that the OOS test should mirror exactly.
    params_path = STRAT_DIR / params_name
    params_path.write_text(
        json.dumps(
            {
                "mode": "oos" if args.oos else "is",
                "lookback_months": args.lookback_months,
                "skip_months": args.skip_months,
                "vol_filter_months": args.vol_filter_months,
                "top_pct": args.top_pct,
                "vol_filter_pct": args.vol_filter_pct,
                "max_weight": args.max_weight,
                "min_universe_size": args.min_universe_size,
            },
            indent=2,
        )
    )
    print(f"  wrote {params_path}")

    # Summary
    print("\n=== Strategy summary ===")
    by_date = positions.groupby("date").agg(
        n_positions=("ticker", "count"),
        total_weight=("weight", "sum"),
        median_signal=("signal", "median"),
        median_vol=("filter_vol", "median"),
    )
    print(by_date.to_string(float_format=lambda x: f"{x:.4f}"))
    print(
        f"\nRebalance count: {by_date.shape[0]} months   "
        f"avg positions/month: {by_date['n_positions'].mean():.1f}"
    )

    last_date = positions["date"].max()
    latest = positions[positions["date"] == last_date].sort_values(
        "signal", ascending=False
    )
    print(
        f"\nTop 10 picks on the latest rebalance "
        f"({pd.Timestamp(last_date).date()}):"
    )
    print(latest.head(10).to_string(index=False, float_format=lambda x: f"{x:.4f}"))


if __name__ == "__main__":
    main()
