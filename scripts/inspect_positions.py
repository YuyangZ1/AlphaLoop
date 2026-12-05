"""
Sanity check the IS strategy positions.

Reads data/strategy/positions_is.parquet and prints:
    - rebalance dates and position counts per date
    - total weight per rebalance (should be ~1 unless cap binds)
    - signal & vol distribution stats
    - turnover (Jaccard distance) between consecutive rebalances
    - top 10 positions on the latest IS rebalance

Usage:
    python -m scripts.inspect_positions
"""

from __future__ import annotations

from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
POSITIONS = ROOT / "data" / "strategy" / "positions_is.parquet"


def main() -> None:
    if not POSITIONS.exists():
        raise SystemExit(
            f"{POSITIONS} not found. Run `python -m strategy.run` first."
        )
    positions = pd.read_parquet(POSITIONS)

    print("=== Rebalance schedule ===")
    by_date = (
        positions.groupby("date")
        .agg(
            n_positions=("ticker", "count"),
            total_weight=("weight", "sum"),
            median_signal=("signal", "median"),
            median_vol=("filter_vol", "median"),
        )
        .sort_index()
    )
    print(by_date.to_string(float_format=lambda x: f"{x:.4f}"))

    print(
        f"\nRebalance months: {by_date.shape[0]}   "
        f"avg positions/month: {by_date['n_positions'].mean():.1f}"
    )

    print("\n=== Turnover between consecutive rebalances ===")
    dates_sorted = sorted(positions["date"].unique())
    print(f"{'date':<12}  {'kept':>4}  {'left':>4}  {'new':>4}  {'turnover':>8}")
    prev: set[str] = set()
    for d in dates_sorted:
        current = set(positions[positions["date"] == d]["ticker"])
        if not prev:
            print(
                f"{pd.Timestamp(d).date()!s:<12}  "
                f"{'-':>4}  {'-':>4}  {len(current):>4}  {'-':>8}"
            )
        else:
            kept = current & prev
            left = prev - current
            new = current - prev
            turnover = 1 - len(kept) / max(len(current | prev), 1)
            print(
                f"{pd.Timestamp(d).date()!s:<12}  "
                f"{len(kept):>4}  {len(left):>4}  {len(new):>4}  "
                f"{turnover:>8.2%}"
            )
        prev = current

    print("\n=== Top 10 picks on the latest IS rebalance ===")
    last_date = positions["date"].max()
    latest = (
        positions[positions["date"] == last_date]
        .sort_values("signal", ascending=False)
        .head(10)
    )
    print(latest.to_string(index=False, float_format=lambda x: f"{x:.4f}"))


if __name__ == "__main__":
    main()
