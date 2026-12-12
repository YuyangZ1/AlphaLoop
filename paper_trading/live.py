"""
The strategy on fresh data: trading calendar, daily bars and target weights.

The scheduled paper trading (paper_trading/daily.py) rebuilds the target
portfolio from fresh Alpaca bars rather than reading the stored backtest
positions. Every rule is shared with the research pipeline:

  - the universe is universe/sp500_constituents.csv;
  - bars are aligned to the NYSE calendar and low-quality tickers dropped by
    cleaning.clean.clean_long, with the same thresholds;
  - the signal and portfolio come from strategy.signal and
    strategy.portfolio, with the parameters frozen in
    data/strategy/params_oos.json.

The panel ends on the rebalance date itself, so nothing after the signal
date can reach the weights. Its length matches the 500 sessions of the
research panel, so the cleaning rules see a window of the same size.

Rebalance dates are the last NYSE session of each calendar month, taken
from the exchange calendar: a month counts only once its last session has
closed.
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

import pandas as pd
import pandas_market_calendars as mcal

from cleaning.clean import clean_long
from strategy.portfolio import build_positions, monthly_rebalance_dates
from strategy.signal import compute_filter_volatility, compute_risk_adjusted_momentum

ROOT = Path(__file__).resolve().parent.parent
PARAMS_FILE = ROOT / "data" / "strategy" / "params_oos.json"
UNIVERSE_FILE = ROOT / "universe" / "sp500_constituents.csv"

# Sessions in the panel the weights are computed on; the research panel had 500.
PANEL_SESSIONS = 500
# A session's bars are used only this long after its close.
SETTLE = pd.Timedelta(minutes=45)
EXCHANGE_TZ = "America/New_York"

PARAM_KEYS = ("lookback_months", "skip_months", "vol_filter_months", "top_pct",
              "vol_filter_pct", "max_weight", "min_universe_size")


# --------------------------------------------------------------------------
# Calendar
# --------------------------------------------------------------------------

def nyse_schedule(start, end) -> pd.DataFrame:
    """NYSE sessions between start and end (inclusive), with UTC close times."""
    return mcal.get_calendar("NYSE").schedule(start_date=start, end_date=end)


def last_completed_session(now: datetime) -> pd.Timestamp:
    """The latest session whose close is at least SETTLE before `now`.

    Early closes (13:00 ET) come from the calendar, so the day after
    Thanksgiving counts from 13:45 ET.
    """
    now = pd.Timestamp(now)
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    sched = nyse_schedule(now.normalize() - pd.Timedelta(days=14), now.normalize())
    closed = sched[sched["market_close"] + SETTLE <= now.tz_convert("UTC")]
    if closed.empty:
        raise RuntimeError(f"no completed NYSE session in the two weeks before {now}")
    return pd.Timestamp(closed.index[-1])


def session_open(now: datetime) -> bool:
    """True while a regular NYSE session is open.

    Market orders sent then would fill at intraday prices; sent before the
    open or after the close, they fill at the next open, as the strategy
    assumes. Early closes come from the calendar.
    """
    now = pd.Timestamp(now)
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    day = now.tz_convert(EXCHANGE_TZ).normalize().tz_localize(None)
    sched = nyse_schedule(day, day)
    if sched.empty:
        return False
    utc = now.tz_convert("UTC")
    return bool(sched["market_open"].iloc[0] <= utc < sched["market_close"].iloc[0])


def month_end_sessions(start, as_of) -> pd.DatetimeIndex:
    """Last session of each calendar month, for months whose last session <= as_of.

    The calendar is read past the end of as_of's month, so a session is only
    called the month's last when the exchange calendar says no later one exists.
    """
    as_of = pd.Timestamp(as_of)
    horizon = (as_of + pd.offsets.MonthEnd(1)) + pd.Timedelta(days=7)
    sessions = pd.DatetimeIndex(nyse_schedule(start, horizon).index)
    ends = monthly_rebalance_dates(sessions)
    return ends[ends <= as_of]


def latest_rebalance_date(as_of) -> pd.Timestamp:
    """The most recent month-end session on or before as_of."""
    as_of = pd.Timestamp(as_of)
    ends = month_end_sessions(as_of - pd.Timedelta(days=70), as_of)
    return pd.Timestamp(ends[-1])


def next_rebalance_date(after) -> pd.Timestamp:
    """The first month-end session strictly after `after`."""
    after = pd.Timestamp(after)
    ends = month_end_sessions(after, after + pd.Timedelta(days=70))
    return pd.Timestamp(ends[ends > after][0])


def panel_sessions(end, n: int = PANEL_SESSIONS) -> pd.DatetimeIndex:
    """The n sessions ending on `end` (which must be a session)."""
    end = pd.Timestamp(end)
    days = int(n * 1.6) + 30
    sessions = pd.DatetimeIndex(nyse_schedule(end - pd.Timedelta(days=days), end).index)
    if len(sessions) < n or sessions[-1] != end:
        raise ValueError(f"{end.date()} is not an NYSE session")
    return sessions[-n:]


# --------------------------------------------------------------------------
# Data
# --------------------------------------------------------------------------

def load_params(path: Path = PARAMS_FILE) -> dict:
    params = json.loads(Path(path).read_text())
    if params.get("mode") != "oos":
        raise ValueError(f"{path} is not the frozen out-of-sample spec")
    return {k: params[k] for k in PARAM_KEYS}


def load_universe(path: Path = UNIVERSE_FILE) -> list[str]:
    return sorted(pd.read_csv(path)["ticker"].astype(str).unique())


def bars_to_long(bars: pd.DataFrame) -> pd.DataFrame:
    """Alpaca's multi-index bar frame -> (ticker, date, open, ..., vwap).

    Daily bars are stamped at midnight New York time; the date is taken in
    that zone so a bar never lands on the neighbouring day.
    """
    if bars.empty:
        return pd.DataFrame(columns=["ticker", "date", "open", "high", "low",
                                     "close", "volume", "vwap"])
    df = bars.reset_index()
    ts = pd.to_datetime(df["timestamp"], utc=True).dt.tz_convert(EXCHANGE_TZ)
    df["date"] = pd.to_datetime(ts.dt.date)
    df = df.rename(columns={"symbol": "ticker"})
    return df[["ticker", "date", "open", "high", "low", "close", "volume", "vwap"]]


def fetch_daily_bars(data_client, tickers, start, end, adjustment: str = "split") -> pd.DataFrame:
    """Daily SIP bars for `tickers` over [start, end], as a long frame.

    adjustment "split" matches the research data (split-adjusted price
    returns, see docs/ATTRIBUTION.md, A-002); "all" also adjusts for
    dividends and is used for SPY's total return.
    """
    from alpaca.data.enums import Adjustment, DataFeed
    from alpaca.data.requests import StockBarsRequest
    from alpaca.data.timeframe import TimeFrame

    # A daily bar is stamped at midnight New York time, so noon on the last
    # day still includes it. The bound must not be later: the data plan
    # refuses SIP queries reaching into the last 15 minutes, and a run that
    # starts shortly after 23:00 would ask for exactly that (P-013).
    start = pd.Timestamp(start).tz_localize(EXCHANGE_TZ)
    end = (pd.Timestamp(end) + pd.Timedelta(hours=12)).tz_localize(EXCHANGE_TZ)
    req = StockBarsRequest(
        symbol_or_symbols=list(tickers),
        timeframe=TimeFrame.Day,
        start=start.to_pydatetime(),
        end=end.to_pydatetime(),
        adjustment=Adjustment(adjustment),
        feed=DataFeed.SIP,
    )
    return bars_to_long(data_client.get_stock_bars(req).df)


def build_close_panel(long_df: pd.DataFrame, sessions: pd.DatetimeIndex):
    """Clean the bars with the research rules; return (close_wide, dropped)."""
    long_df = long_df[long_df["date"].isin(sessions)]
    panel, dropped = clean_long(long_df, sessions)
    wide = panel.pivot(index="date", columns="ticker", values="close").sort_index()
    return wide, dropped


def compute_targets(close_wide: pd.DataFrame, params: dict, rebalance_date) -> pd.DataFrame:
    """Target weights on `rebalance_date` from a panel that ends on that date.

    Returns columns ticker, weight, signal, sorted by signal (highest first).
    """
    rebalance_date = pd.Timestamp(rebalance_date)
    if close_wide.index[-1] != rebalance_date:
        raise ValueError(
            f"panel ends {close_wide.index[-1].date()}, not on the rebalance date "
            f"{rebalance_date.date()}"
        )
    signal = compute_risk_adjusted_momentum(
        close_wide, lookback_months=params["lookback_months"], skip_months=params["skip_months"]
    )
    filter_vol = compute_filter_volatility(close_wide, lookback_months=params["vol_filter_months"])
    positions = build_positions(
        signal, filter_vol,
        top_pct=params["top_pct"], vol_filter_pct=params["vol_filter_pct"],
        max_weight=params["max_weight"], min_universe_size=params["min_universe_size"],
    )
    if positions.empty:
        raise ValueError("the strategy produced no positions")
    latest = positions[positions["date"] == rebalance_date]
    if latest.empty:
        raise ValueError(f"no positions on {rebalance_date.date()}")
    return (latest[["ticker", "weight", "signal"]]
            .sort_values(["signal", "ticker"], ascending=[False, True])
            .reset_index(drop=True))


def check_targets(targets: pd.DataFrame, params: dict, universe) -> None:
    """Refuse a target portfolio that does not look like the strategy's.

    The frozen backtest held 93 names at 1/93 each; these bounds catch a
    broken data pull (too few names, weights that do not sum to about 1)
    without encoding that exact count.
    """
    n = len(targets)
    if not 20 <= n <= 200:
        raise ValueError(f"{n} target names; expected 20-200")
    if targets["ticker"].duplicated().any():
        raise ValueError("duplicate tickers in the targets")
    unknown = set(targets["ticker"]) - set(universe)
    if unknown:
        raise ValueError(f"tickers outside the universe: {sorted(unknown)}")
    w = targets["weight"]
    if (w <= 0).any() or (w > params["max_weight"] + 1e-12).any():
        raise ValueError("a target weight is outside (0, max_weight]")
    if not 0.9 <= w.sum() <= 1.0 + 1e-9:
        raise ValueError(f"target weights sum to {w.sum():.4f}")


def targets_for(data_client, rebalance_date, params=None, universe=None):
    """Fetch, clean and compute: the strategy's targets on a rebalance date.

    Returns (targets, info) where info describes the data used.
    """
    params = params or load_params()
    universe = universe or load_universe()
    sessions = panel_sessions(rebalance_date)
    bars = fetch_daily_bars(data_client, universe, sessions[0], sessions[-1])
    if bars.empty or bars["date"].max() != pd.Timestamp(rebalance_date):
        last = None if bars.empty else bars["date"].max().date()
        raise RuntimeError(f"no bars for {pd.Timestamp(rebalance_date).date()} (latest: {last})")
    wide, dropped = build_close_panel(bars, sessions)
    # Point in time, a name can only be bought if it traded on the signal
    # date. The cleaning rules carry a price over gaps of up to 30 sessions,
    # which also carries a name that has stopped trading (taken over,
    # delisted) up to the rebalance date with a stale price; such a name is
    # left out of the ranking.
    traded = set(bars.loc[bars["date"] == pd.Timestamp(rebalance_date), "ticker"])
    no_trade = sorted(set(wide.columns) - traded)
    wide = wide.drop(columns=no_trade)
    targets = compute_targets(wide, params, rebalance_date)
    check_targets(targets, params, universe)
    info = {
        "source": "Alpaca daily bars, SIP feed, split-adjusted",
        "panel_start": str(sessions[0].date()),
        "panel_end": str(sessions[-1].date()),
        "tickers_requested": len(universe),
        "tickers_with_bars": int(bars["ticker"].nunique()),
        "tickers_after_cleaning": int(wide.shape[1] + len(no_trade)),
        "dropped": dropped,
        "no_trade_on_date": no_trade,
    }
    return targets, info


def spy_returns(data_client, start, end) -> pd.Series:
    """SPY's daily total return (split- and dividend-adjusted), indexed by date."""
    bars = fetch_daily_bars(data_client, ["SPY"], start, end, adjustment="all")
    close = bars.set_index("date")["close"].sort_index()
    return close.pct_change(fill_method=None).dropna()

