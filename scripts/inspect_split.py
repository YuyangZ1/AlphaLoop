"""
Inspect the IS / OOS split.

Reads split.json + both IS/OOS panels and reports:
    - the split boundary
    - day counts on each side
    - that the two panels don't overlap (no leakage)
    - that no ticker disappeared between IS and OOS
    - first/last few dates of each side

Usage:
    python -m scripts.inspect_split
"""

from __future__ import annotations

import json
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
CLEAN = ROOT / "data" / "clean"


def main() -> None:
    split_path = CLEAN / "split.json"
    if not split_path.exists():
        raise SystemExit(
            f"{split_path} not found. Run `python -m splits.split` first."
        )
    meta = json.loads(split_path.read_text())

    print("=== Split metadata ===")
    print(json.dumps(meta, indent=2))

    is_long = pd.read_parquet(CLEAN / "panel_long_is.parquet")
    oos_long = pd.read_parquet(CLEAN / "panel_long_oos.parquet")
    is_wide = pd.read_parquet(CLEAN / "close_wide_is.parquet")
    oos_wide = pd.read_parquet(CLEAN / "close_wide_oos.parquet")

    is_long["date"] = pd.to_datetime(is_long["date"])
    oos_long["date"] = pd.to_datetime(oos_long["date"])
    is_wide.index = pd.to_datetime(is_wide.index)
    oos_wide.index = pd.to_datetime(oos_wide.index)

    print("\n=== Panel shapes ===")
    print(f"  IS  long:  {len(is_long):,} rows")
    print(f"  IS  wide:  {is_wide.shape[0]} days × {is_wide.shape[1]} tickers")
    print(f"  OOS long:  {len(oos_long):,} rows")
    print(f"  OOS wide:  {oos_wide.shape[0]} days × {oos_wide.shape[1]} tickers")

    print("\n=== Leakage check ===")
    overlap = set(is_wide.index) & set(oos_wide.index)
    print(f"  shared dates between IS and OOS: {len(overlap)}   (must be 0)")
    if overlap:
        print("  WARNING: overlap detected:", sorted(overlap)[:5])

    print("\n=== Ticker continuity ===")
    is_tickers = set(is_wide.columns)
    oos_tickers = set(oos_wide.columns)
    only_is = is_tickers - oos_tickers
    only_oos = oos_tickers - is_tickers
    print(f"  tickers in IS:           {len(is_tickers)}")
    print(f"  tickers in OOS:          {len(oos_tickers)}")
    print(f"  IS-only (dropped after): {len(only_is)}")
    print(f"  OOS-only (new):          {len(only_oos)}")

    print("\n=== Boundary preview ===")
    print(f"  IS tail   ({is_wide.index[-3].date()} → {is_wide.index[-1].date()}):")
    print(is_wide.iloc[-3:, :5].to_string())
    print(f"\n  OOS head  ({oos_wide.index[0].date()} → {oos_wide.index[2].date()}):")
    print(oos_wide.iloc[:3, :5].to_string())


if __name__ == "__main__":
    main()
