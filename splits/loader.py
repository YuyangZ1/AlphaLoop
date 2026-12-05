"""
Disciplined loaders for the IS / OOS panels.

The whole point of the Step 3 split is: **never look at OOS during
strategy design**. To enforce that as much as a small project can,
strategy code should import from here:

    from splits.loader import load_in_sample
    long_df, wide = load_in_sample()

When (and only when) you're ready to run the final backtest, call:

    from splits.loader import load_out_of_sample
    oos_long, oos_wide = load_out_of_sample(acknowledge_lock=True)

The `acknowledge_lock=True` flag is a friction step — it forces the
caller to be explicit about touching OOS data, so an accidental import
during strategy design can't silently leak. The split metadata is read
from `data/clean/split.json`, the single source of truth.
"""

from __future__ import annotations

import json
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
CLEAN_DIR = ROOT / "data" / "clean"
SPLIT_FILE = CLEAN_DIR / "split.json"


def split_metadata() -> dict:
    """Return the split metadata dict. Raises if the split hasn't run."""
    if not SPLIT_FILE.exists():
        raise SystemExit(
            f"{SPLIT_FILE} not found. Run `python -m splits.split` first."
        )
    return json.loads(SPLIT_FILE.read_text())


def load_in_sample() -> tuple[pd.DataFrame, pd.DataFrame]:
    """Load the IS long panel and IS wide-close panel."""
    meta = split_metadata()
    long_df = pd.read_parquet(CLEAN_DIR / "panel_long_is.parquet")
    wide = pd.read_parquet(CLEAN_DIR / "close_wide_is.parquet")
    long_df["date"] = pd.to_datetime(long_df["date"])
    wide.index = pd.to_datetime(wide.index)
    print(
        f"[loader] IS:  {meta['in_sample']['start']} → {meta['in_sample']['end']}  "
        f"({meta['in_sample']['n_days']} days, {wide.shape[1]} tickers)"
    )
    return long_df, wide


def load_out_of_sample(
    acknowledge_lock: bool = False,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """
    Load the OOS panels — only the final backtest step should call this.

    Args:
        acknowledge_lock: must be True. Set this only when you're really
            ready to run the locked-in OOS backtest. The flag is a
            friction step, not a security boundary.
    """
    if not acknowledge_lock:
        raise RuntimeError(
            "Refusing to load OOS data without acknowledge_lock=True. "
            "This is the gatekeeper for the out-of-sample period. "
            "Call load_out_of_sample(acknowledge_lock=True) only when "
            "your strategy is frozen and you are ready to run the final "
            "backtest."
        )
    meta = split_metadata()
    long_df = pd.read_parquet(CLEAN_DIR / "panel_long_oos.parquet")
    wide = pd.read_parquet(CLEAN_DIR / "close_wide_oos.parquet")
    long_df["date"] = pd.to_datetime(long_df["date"])
    wide.index = pd.to_datetime(wide.index)
    print(
        f"[loader] OOS: {meta['out_of_sample']['start']} → "
        f"{meta['out_of_sample']['end']}  "
        f"({meta['out_of_sample']['n_days']} days, {wide.shape[1]} tickers)"
    )
    return long_df, wide


def load_full_panel(
    acknowledge_lock: bool = False,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """
    Load the FULL (IS + OOS) cleaned panel.

    This is needed for OOS strategy generation: the signal at an OOS
    rebalance date T requires the trailing 7 months of price data, which
    spans IS history. We are not "tuning" on that history — only reading
    it as a lookback — but loading the full panel still grants access to
    OOS prices, so it sits behind the same acknowledge_lock guard as
    `load_out_of_sample`.
    """
    if not acknowledge_lock:
        raise RuntimeError(
            "Refusing to load the full panel without acknowledge_lock=True. "
            "Use load_in_sample() during strategy design. Only call "
            "load_full_panel(acknowledge_lock=True) when you are ready "
            "to generate OOS positions for the locked-in backtest."
        )
    long_df = pd.read_parquet(CLEAN_DIR / "panel_long.parquet")
    wide = pd.read_parquet(CLEAN_DIR / "close_wide.parquet")
    long_df["date"] = pd.to_datetime(long_df["date"])
    wide.index = pd.to_datetime(wide.index)
    print(
        f"[loader] FULL panel: {wide.index.min().date()} → "
        f"{wide.index.max().date()}  "
        f"({wide.shape[0]} days, {wide.shape[1]} tickers)"
    )
    return long_df, wide
