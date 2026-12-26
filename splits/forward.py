"""
The second out-of-sample period: data that did not exist when the strategy
was frozen.

The first out-of-sample window (data/clean/split.json) ends on 2026-06-05,
the last day of the research download. Everything after it is new. This
module defines the second window over that new data and loads it behind the
same lock as the first:

  - It starts on the first NYSE session after the first window ends, so the
    two never overlap.
  - It ends on the last session of a completed month. The backtest treats
    the last day of every month in the panel as a rebalance, so a window
    ending mid-month would add a rebalance the strategy never makes.

Its data lives under data/forward/, apart from the research download, which
stays as it was. The panel there also covers the year before the window: the
signal and the volatility filter need that history as lookback.

    data/forward/raw/{ticker}.parquet     bars from Massive, split-adjusted
    data/forward/clean/panel_long.parquet cleaned with the research rules
    data/forward/clean/close_wide.parquet
    data/forward/window.json              the window, and when it was set
"""

from __future__ import annotations

import json
from pathlib import Path

import pandas as pd
import pandas_market_calendars as mcal

from splits.loader import split_metadata

ROOT = Path(__file__).resolve().parent.parent
FORWARD_DIR = ROOT / "data" / "forward"
RAW_DIR = FORWARD_DIR / "raw"
CLEAN_DIR = FORWARD_DIR / "clean"
WINDOW_FILE = FORWARD_DIR / "window.json"


def nyse_sessions(start, end) -> pd.DatetimeIndex:
    schedule = mcal.get_calendar("NYSE").schedule(start_date=start, end_date=end)
    return pd.DatetimeIndex(schedule.index).normalize()


def second_window(first_end, as_of) -> tuple[pd.Timestamp, pd.Timestamp]:
    """First session after `first_end`, and the last month-end session on or
    before `as_of`. Raises if no complete month lies between them."""
    first_end = pd.Timestamp(first_end).normalize()
    as_of = pd.Timestamp(as_of).normalize()
    sessions = nyse_sessions(first_end, as_of)
    after = sessions[sessions > first_end]
    if after.empty:
        raise ValueError(f"no session after {first_end.date()} up to {as_of.date()}")
    start = after[0]
    # Month-end sessions: the last session of each month, counted only when
    # the month is over by as_of (the next session would be in a new month).
    full = nyse_sessions(first_end, as_of + pd.offsets.Day(10))
    s = pd.Series(full, index=full)
    last = s.groupby(s.dt.to_period("M")).last()
    ends = pd.DatetimeIndex(last.values)
    ends = ends[(ends >= start) & (ends <= as_of)]
    # A month counts only if as_of reaches its last session.
    if ends.empty:
        raise ValueError(f"no complete month between {start.date()} and {as_of.date()}")
    return start, ends[-1]


def window() -> dict:
    """The second window as written by `scripts.second_oos --build`."""
    if not WINDOW_FILE.exists():
        raise SystemExit(f"{WINDOW_FILE} not found. Run `python -m scripts.second_oos --build` first.")
    return json.loads(WINDOW_FILE.read_text())


def check_after_first(meta: dict) -> None:
    """The second window must start after the first one ends."""
    first_end = pd.Timestamp(split_metadata()["out_of_sample"]["end"])
    if pd.Timestamp(meta["start"]) <= first_end:
        raise ValueError(f"second window starts {meta['start']}, not after {first_end.date()}")


def load_forward_panel(acknowledge_lock: bool = False) -> tuple[pd.DataFrame, pd.DataFrame]:
    """The forward panel: the year of lookback and the second window.

    Behind the same friction step as the first window's loaders: only the
    one-shot run and the export, which reads its result, call it.
    """
    if not acknowledge_lock:
        raise RuntimeError(
            "Refusing to load the second out-of-sample panel without "
            "acknowledge_lock=True. It is read once, by the frozen strategy."
        )
    long_df = pd.read_parquet(CLEAN_DIR / "panel_long.parquet")
    wide = pd.read_parquet(CLEAN_DIR / "close_wide.parquet")
    long_df["date"] = pd.to_datetime(long_df["date"])
    wide.index = pd.to_datetime(wide.index)
    return long_df, wide


def load_second_window(acknowledge_lock: bool = False) -> pd.DataFrame:
    """Close prices restricted to the second window."""
    _, wide = load_forward_panel(acknowledge_lock=acknowledge_lock)
    meta = window()
    return wide.loc[meta["start"]:meta["end"]]
