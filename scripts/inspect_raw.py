"""
Quick sanity check on raw data pulled from Massive.

Reads every parquet in data/raw/, prints per-ticker:
    - row count
    - date range
    - first/last close price
    - a head() preview

Run this after `fetcher.fetch_massive` to confirm the data looks reasonable
before moving on to cleaning.

Usage:
    python -m scripts.inspect_raw                # all tickers
    python -m scripts.inspect_raw AAPL MSFT      # subset
"""

from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd

RAW = Path(__file__).resolve().parent.parent / "data" / "raw"


def inspect(ticker: str) -> None:
    path = RAW / f"{ticker}.parquet"
    if not path.exists():
        print(f"[missing] {ticker}: no file at {path}")
        return
    df = pd.read_parquet(path)
    print(f"\n=== {ticker} ===")
    print(f"  rows:       {len(df):,}")
    print(f"  date range: {df['date'].min()} → {df['date'].max()}")
    print(f"  first close: ${df['close'].iloc[0]:.2f}")
    print(f"  last close:  ${df['close'].iloc[-1]:.2f}")
    print(f"  preview:")
    print(df.head(3).to_string(index=False))


def main() -> None:
    if len(sys.argv) > 1:
        tickers = sys.argv[1:]
    else:
        tickers = sorted(p.stem for p in RAW.glob("*.parquet"))
        print(f"Found {len(tickers)} parquet files in {RAW}")
    for t in tickers:
        inspect(t)


if __name__ == "__main__":
    main()
