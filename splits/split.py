"""
Step 3: Split the cleaned panel into in-sample (IS) and out-of-sample (OOS).

Why this exists
---------------
If we design a strategy on the same data we test it on, the backtest is
just curve-fitting and the result is meaningless. The fix is to set aside
a final chunk of history *before* doing any strategy work, then only
touch it ONCE at the end to confirm the strategy still works.

  - In-sample (IS)   ~75% of the window — used freely for designing and
                     tuning the strategy.
  - Out-of-sample    ~25% of the window — locked. The strategy code is
    (OOS)            forbidden from peeking at this during design. It is
                     loaded only by the backtest step.

The split is by DATE (a single cut-off applied to all tickers), not by
row count, so every ticker has the same IS / OOS calendar.

Outputs (under data/clean/)
---------------------------
  - split.json              : the split metadata — split date, dates,
                              fractions. Source of truth for every
                              downstream step.
  - panel_long_is.parquet   : long panel restricted to IS dates
  - panel_long_oos.parquet  : long panel restricted to OOS dates
  - close_wide_is.parquet   : wide close panel restricted to IS dates
  - close_wide_oos.parquet  : wide close panel restricted to OOS dates

Usage
-----
    python -m splits.split                       # default 0.75 / 0.25
    python -m splits.split --in-sample-frac 0.7  # use 70 / 30 instead
"""

from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
CLEAN_DIR = ROOT / "data" / "clean"
SPLIT_FILE = CLEAN_DIR / "split.json"


def _load_panels() -> tuple[pd.DataFrame, pd.DataFrame]:
    long_path = CLEAN_DIR / "panel_long.parquet"
    wide_path = CLEAN_DIR / "close_wide.parquet"
    if not long_path.exists() or not wide_path.exists():
        raise SystemExit(
            f"Missing cleaned outputs in {CLEAN_DIR}. "
            "Run `python -m cleaning.clean` first."
        )
    long_df = pd.read_parquet(long_path)
    wide = pd.read_parquet(wide_path)
    long_df["date"] = pd.to_datetime(long_df["date"])
    wide.index = pd.to_datetime(wide.index)
    return long_df, wide


def split(in_sample_frac: float = 0.75) -> None:
    """Run the split and write all outputs."""
    if not 0.5 <= in_sample_frac <= 0.9:
        raise ValueError(
            f"in_sample_frac={in_sample_frac} is outside the sane range "
            "[0.5, 0.9]. Use a CLI arg if you really mean it."
        )

    long_df, wide = _load_panels()

    # 1. Choose the cut-off date by trading-day index, not calendar days,
    #    so the proportions are honest regardless of weekends/holidays.
    all_dates = wide.index.sort_values()
    n_total = len(all_dates)
    cut_idx = int(round(n_total * in_sample_frac))
    cut_idx = max(1, min(cut_idx, n_total - 1))  # ensure both sides non-empty

    is_dates = all_dates[:cut_idx]
    oos_dates = all_dates[cut_idx:]
    split_date = oos_dates[0]  # first OOS date — the "lock" boundary

    print(f"Total trading days:  {n_total}")
    print(f"Cut-off (first OOS): {split_date.date()}")
    print(
        f"In-sample window:    {is_dates[0].date()} → {is_dates[-1].date()}  "
        f"({len(is_dates)} days)"
    )
    print(
        f"Out-of-sample:       {oos_dates[0].date()} → {oos_dates[-1].date()}  "
        f"({len(oos_dates)} days)"
    )

    # 2. Slice both panels
    long_is = long_df[long_df["date"].isin(is_dates)].copy()
    long_oos = long_df[long_df["date"].isin(oos_dates)].copy()
    wide_is = wide.loc[is_dates]
    wide_oos = wide.loc[oos_dates]

    # 3. Write parquets
    long_is.to_parquet(CLEAN_DIR / "panel_long_is.parquet", index=False)
    long_oos.to_parquet(CLEAN_DIR / "panel_long_oos.parquet", index=False)
    wide_is.to_parquet(CLEAN_DIR / "close_wide_is.parquet")
    wide_oos.to_parquet(CLEAN_DIR / "close_wide_oos.parquet")

    # 4. Write the metadata JSON — this is the single source of truth
    meta = {
        "split_method": "by_trading_day_fraction",
        "in_sample_fraction": in_sample_frac,
        "all_dates": {
            "start": str(all_dates[0].date()),
            "end": str(all_dates[-1].date()),
            "n_days": int(n_total),
        },
        "in_sample": {
            "start": str(is_dates[0].date()),
            "end": str(is_dates[-1].date()),
            "n_days": int(len(is_dates)),
        },
        "out_of_sample": {
            "start": str(oos_dates[0].date()),
            "end": str(oos_dates[-1].date()),
            "n_days": int(len(oos_dates)),
        },
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    SPLIT_FILE.write_text(json.dumps(meta, indent=2))
    print(f"\nWrote {SPLIT_FILE}")
    print(f"Wrote {CLEAN_DIR / 'panel_long_is.parquet'}  "
          f"({len(long_is):,} rows)")
    print(f"Wrote {CLEAN_DIR / 'panel_long_oos.parquet'}  "
          f"({len(long_oos):,} rows)")
    print(f"Wrote {CLEAN_DIR / 'close_wide_is.parquet'}  "
          f"({wide_is.shape[0]} × {wide_is.shape[1]})")
    print(f"Wrote {CLEAN_DIR / 'close_wide_oos.parquet'} "
          f"({wide_oos.shape[0]} × {wide_oos.shape[1]})")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--in-sample-frac",
        type=float,
        default=0.75,
        help="fraction of trading days assigned to IS (default 0.75)",
    )
    args = parser.parse_args()
    split(in_sample_frac=args.in_sample_frac)


if __name__ == "__main__":
    main()
