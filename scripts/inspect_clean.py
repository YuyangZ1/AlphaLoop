"""
Sanity check on the cleaned panel.

Prints:
    - panel shape (tickers × trading days)
    - date range
    - per-ticker missing-close rate distribution
    - top 5 worst-coverage tickers (which should already be dropped)
    - close-price sanity check (min/max per ticker should be plausible)
    - a head() preview of the wide close panel

Run after `cleaning.clean`.

Usage:
    python -m scripts.inspect_clean
"""

from __future__ import annotations

from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
CLEAN = ROOT / "data" / "clean"


def main() -> None:
    long_path = CLEAN / "panel_long.parquet"
    wide_path = CLEAN / "close_wide.parquet"
    if not long_path.exists() or not wide_path.exists():
        raise SystemExit(
            f"Missing cleaned outputs in {CLEAN}. Run `python -m cleaning.clean` first."
        )

    long_df = pd.read_parquet(long_path)
    wide = pd.read_parquet(wide_path)

    print("=== Panel shape ===")
    print(f"  tickers:       {long_df['ticker'].nunique()}")
    print(f"  trading days:  {wide.shape[0]}")
    print(f"  total rows:    {len(long_df):,}")
    print(f"  date range:    {wide.index.min().date()} → {wide.index.max().date()}")

    print("\n=== Per-ticker close coverage ===")
    coverage = wide.notna().sum() / len(wide)
    print(coverage.describe().to_string())
    worst = coverage.nsmallest(5)
    if len(worst) and worst.iloc[0] < 1.0:
        print("\n  Lowest-coverage tickers still in panel:")
        for t, c in worst.items():
            print(f"    {t}: {c:.3f}")

    print("\n=== Close price sanity ===")
    price_stats = long_df.groupby("ticker")["close"].agg(["min", "max"])
    print(price_stats.describe().to_string())
    if (price_stats["min"] <= 0).any():
        print("\n  WARNING: some tickers have non-positive prices:")
        print(price_stats[price_stats["min"] <= 0])

    print("\n=== close_wide.parquet preview ===")
    print(wide.iloc[:5, :5].to_string())


if __name__ == "__main__":
    main()
