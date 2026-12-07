"""
Step 2: Clean & assemble raw OHLCV data into a research-ready panel.

Reads every parquet in data/raw/, aligns each ticker to the NYSE trading
calendar over a common date window, handles missing values, drops tickers
with too little history, and writes two output files to data/clean/:

  - panel_long.parquet : long format (ticker, date, open, high, low,
                        close, volume, vwap). Useful for groupby work.
  - close_wide.parquet : wide format (rows = dates, cols = tickers,
                        values = adjusted close). Useful for strategy
                        + backtest math.

Massive's adjusted close is adjusted for splits, not dividends (checked
against the unadjusted series in docs/ATTRIBUTION.md, A-002), so returns
built from it are price returns. We do NOT touch corporate actions here. The remaining cleaning tasks are:

  1. concat all per-ticker files into one DataFrame
  2. align every ticker to the NYSE trading calendar over a common window
  3. forward-fill within each ticker for sporadic missing days
  4. drop tickers whose coverage is too sparse to trust (default: <80%)
  5. emit the long and wide panels

Usage:
    python -m cleaning.clean
    python -m cleaning.clean --min-coverage 0.9       # stricter
    python -m cleaning.clean --max-missing-streak 5   # extra check
"""

from __future__ import annotations

import argparse
from pathlib import Path

import pandas as pd
import pandas_market_calendars as mcal
from tqdm import tqdm

ROOT = Path(__file__).resolve().parent.parent
RAW_DIR = ROOT / "data" / "raw"
CLEAN_DIR = ROOT / "data" / "clean"

# Tickers we drop unconditionally because Massive's data for them does NOT
# correspond to the security we think it does — usually because the ticker
# was reassigned mid-window (old security delisted, new company took the
# symbol) and Massive only has the dead one. Adjust as we discover more.
KNOWN_BAD_TICKERS = {
    # BNY: BNY Mellon renamed from BK → BNY on 2024-10-28. Massive's "BNY"
    # series stays at ~$10 with frequent zero-volume days, i.e. it's the
    # delisted predecessor, not the bank. Real BNY Mellon trades ~$60-100.
    "BNY",
}


def _load_raw() -> pd.DataFrame:
    """Concatenate every per-ticker parquet under data/raw/."""
    files = sorted(RAW_DIR.glob("*.parquet"))
    if not files:
        raise RuntimeError(
            f"No parquet files in {RAW_DIR}. Run fetcher.fetch_massive first."
        )
    frames = []
    for f in tqdm(files, desc="loading raw"):
        df = pd.read_parquet(f)
        frames.append(df)
    long_df = pd.concat(frames, ignore_index=True)
    long_df["date"] = pd.to_datetime(long_df["date"])
    return long_df


def _nyse_calendar(start: pd.Timestamp, end: pd.Timestamp) -> pd.DatetimeIndex:
    """Return the NYSE trading days between start and end (inclusive)."""
    nyse = mcal.get_calendar("NYSE")
    schedule = nyse.schedule(start_date=start, end_date=end)
    return pd.DatetimeIndex(schedule.index)


def _align_one(
    df: pd.DataFrame, ticker: str, trading_days: pd.DatetimeIndex
) -> pd.DataFrame:
    """Reindex one ticker's data onto the NYSE calendar; forward-fill OHLC+vwap."""
    df = df.sort_values("date").set_index("date")
    df = df.reindex(trading_days)
    # Carry the previous trading day's prices into gaps; volume stays NaN
    # (then 0) since "no trade" is informative.
    price_cols = [c for c in ["open", "high", "low", "close", "vwap"] if c in df.columns]
    df[price_cols] = df[price_cols].ffill()
    if "volume" in df.columns:
        df["volume"] = df["volume"].fillna(0)
    df["ticker"] = ticker
    df.index.name = "date"
    return df.reset_index()


def clean_long(
    long_df: pd.DataFrame,
    trading_days: pd.DatetimeIndex,
    min_coverage: float = 0.8,
    max_missing_streak: int = 30,
    max_zero_volume_frac: float = 0.30,
) -> tuple[pd.DataFrame, dict[str, list[str]]]:
    """
    Align long-format bars to `trading_days` and drop low-quality tickers.

    Returns the cleaned long panel and, for every dropped ticker, the
    reasons it was dropped. Used by `clean()` for the research panel and by
    the scheduled paper trading (paper_trading/live.py) on fresh bars, so
    both apply the same rules. Thresholds are described in `clean()`.
    """
    aligned: list[pd.DataFrame] = []
    for ticker, group in long_df.groupby("ticker"):
        aligned.append(_align_one(group, ticker, trading_days))
    panel = pd.concat(aligned, ignore_index=True)

    coverage = (
        panel.dropna(subset=["close"])
        .groupby("ticker")
        .size()
        .div(len(trading_days))
    )
    bad_coverage = coverage[coverage < min_coverage].index.tolist()

    # Long contiguous gaps in close (a NaN run > max_missing_streak)
    def _max_gap(s: pd.Series) -> int:
        is_na = s.isna()
        if not is_na.any():
            return 0
        # Run-length: id each contiguous group of equal values, count NaN runs
        run_id = (is_na != is_na.shift()).cumsum()
        return int(is_na.groupby(run_id).sum().max())

    max_gaps = panel.groupby("ticker")["close"].apply(_max_gap)
    bad_gaps = max_gaps[max_gaps > max_missing_streak].index.tolist()

    # Stale forward-fill detector: high fraction of zero-volume days means
    # the underlying security stopped trading and our ffill is masking it.
    zero_vol_frac = (
        (panel["volume"] == 0).groupby(panel["ticker"]).mean()
    )
    bad_zero_vol = zero_vol_frac[zero_vol_frac > max_zero_volume_frac].index.tolist()

    drop_set = (
        set(bad_coverage)
        | set(bad_gaps)
        | set(bad_zero_vol)
        | (set(KNOWN_BAD_TICKERS) & set(panel["ticker"]))
    )
    reasons: dict[str, list[str]] = {}
    for t in sorted(drop_set):
        reason = []
        if t in bad_coverage:
            reason.append(f"coverage={coverage[t]:.2f}")
        if t in bad_gaps:
            reason.append(f"max_gap={max_gaps[t]}d")
        if t in bad_zero_vol:
            reason.append(f"zero_vol={zero_vol_frac[t]:.2f}")
        if t in KNOWN_BAD_TICKERS:
            reason.append("known-bad")
        reasons[t] = reason
    if drop_set:
        panel = panel[~panel["ticker"].isin(drop_set)]
    return panel, reasons


def clean(
    min_coverage: float = 0.8,
    max_missing_streak: int = 30,
    max_zero_volume_frac: float = 0.30,
) -> None:
    """
    Run the full cleaning pipeline.

    Args:
        min_coverage: drop a ticker if (non-NaN closes) / (total trading days)
            falls below this. Default 0.8 = 80%.
        max_missing_streak: drop a ticker if it has a contiguous run of
            missing closes longer than this. Catches tickers that went dark
            for a quarter then came back.
        max_zero_volume_frac: drop a ticker if more than this fraction of
            its trading days have volume = 0. Catches tickers where Massive
            returned data for a delisted predecessor (e.g. BNY): the price
            line freezes and volume goes to 0 for the second half of the
            window.
    """
    CLEAN_DIR.mkdir(parents=True, exist_ok=True)

    print("Step 1/5: loading raw parquets...")
    long_df = _load_raw()
    print(f"  loaded {long_df['ticker'].nunique()} tickers, {len(long_df):,} rows")

    print("Step 2/5: building common date window + NYSE calendar...")
    start = long_df["date"].min()
    end = long_df["date"].max()
    trading_days = _nyse_calendar(start, end)
    print(f"  window: {start.date()} → {end.date()} ({len(trading_days)} trading days)")

    print("Steps 3-4/5: aligning each ticker to the calendar, dropping low-quality tickers...")
    panel, reasons = clean_long(
        long_df, trading_days, min_coverage, max_missing_streak, max_zero_volume_frac
    )
    if reasons:
        print(f"  dropping {len(reasons)} tickers:")
        for t, reason in reasons.items():
            print(f"    {t}: {', '.join(reason)}")
    else:
        print("  all tickers passed quality bar")

    print("Step 5/5: writing outputs...")
    long_path = CLEAN_DIR / "panel_long.parquet"
    panel = panel[["ticker", "date", "open", "high", "low", "close", "volume", "vwap"]]
    panel.to_parquet(long_path, index=False)
    print(f"  wrote long panel:  {long_path}  ({len(panel):,} rows)")

    wide = (
        panel.pivot(index="date", columns="ticker", values="close").sort_index()
    )
    wide_path = CLEAN_DIR / "close_wide.parquet"
    wide.to_parquet(wide_path)
    print(
        f"  wrote wide close:  {wide_path}  "
        f"({wide.shape[0]} days × {wide.shape[1]} tickers)"
    )

    print(
        f"\nDone. Universe after cleaning: {panel['ticker'].nunique()} tickers, "
        f"{wide.shape[0]} trading days."
    )


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--min-coverage",
        type=float,
        default=0.8,
        help="minimum fraction of trading days a ticker must have (default 0.8)",
    )
    parser.add_argument(
        "--max-missing-streak",
        type=int,
        default=30,
        help="drop ticker if any contiguous missing run exceeds this (days)",
    )
    parser.add_argument(
        "--max-zero-volume-frac",
        type=float,
        default=0.30,
        help="drop ticker if more than this fraction of days have volume=0",
    )
    args = parser.parse_args()
    clean(
        min_coverage=args.min_coverage,
        max_missing_streak=args.max_missing_streak,
        max_zero_volume_frac=args.max_zero_volume_frac,
    )


if __name__ == "__main__":
    main()
