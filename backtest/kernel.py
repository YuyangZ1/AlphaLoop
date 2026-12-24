"""
pandas interface to the C++ backtest kernel (cpp/src/backtest.cpp).

The kernel runs the whole research pipeline for one parameter set: the
signal (strategy/signal.py), the monthly portfolio (strategy/portfolio.py)
and the daily NAV (backtest/engine.py). Those Python modules stay the
reference; this module returns the same DataFrames they do, so the two can be
compared on every row (tests/test_kernel.py).

Build the module first:

    scripts/build_kernel.sh

Usage:

    from backtest import kernel
    positions, result = kernel.run_pipeline(close_wide, params)
    table = kernel.sweep(close_wide, grid)          # one row per parameter set
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping

import numpy as np
import pandas as pd

try:
    from backtest import _kernel  # type: ignore[attr-defined]  # compiled module, no type information
except ImportError as exc:  # pragma: no cover - exercised only without a build
    _kernel = None
    _IMPORT_ERROR = exc

PARAM_KEYS = (
    "lookback_months", "skip_months", "vol_filter_months", "top_pct",
    "vol_filter_pct", "max_weight", "min_universe_size",
)
METRIC_KEYS = (
    "total_return", "cagr", "ann_return", "ann_vol", "sharpe",
    "max_drawdown", "hit_rate", "n_days",
)


def available() -> bool:
    return _kernel is not None


def _require():
    if _kernel is None:
        raise ImportError(
            "The C++ backtest kernel is not built. Run scripts/build_kernel.sh."
        ) from _IMPORT_ERROR
    return _kernel


def month_keys(index: pd.DatetimeIndex) -> np.ndarray:
    """One key per day, equal within a calendar month (year * 12 + month)."""
    index = pd.DatetimeIndex(index)
    return (index.year * 12 + index.month).to_numpy(dtype=np.int32)


def make_panel(close_wide: pd.DataFrame):
    """Copy a wide close-price DataFrame (dates x tickers) into the kernel."""
    k = _require()
    if not close_wide.index.is_monotonic_increasing:
        raise ValueError("close_wide must be sorted by date")
    close = np.ascontiguousarray(close_wide.to_numpy(dtype=np.float64))
    return k.Panel(close, month_keys(close_wide.index))


def make_params(params: Mapping | None = None):
    """Kernel parameters from a dict like params_is.json (other keys ignored)."""
    k = _require()
    params = dict(params or {})
    return k.StrategyParams(**{key: params[key] for key in PARAM_KEYS if key in params})


def _day(index: pd.DatetimeIndex, when, side: str) -> int:
    """Position of `when` in `index`: the first day on or after it (side='left')
    or the last day on or before it (side='right')."""
    pos = int(index.searchsorted(pd.Timestamp(when), side=side))
    return pos if side == "left" else pos - 1


def run_pipeline(
    close_wide: pd.DataFrame,
    params: Mapping | None = None,
    cost_bps_per_side: float = 5.0,
    *,
    rebalance_start=None,
    rebalance_end=None,
    backtest_start=None,
    panel=None,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """
    Positions and daily backtest for one parameter set.

    Equivalent to build_positions(...) restricted to rebalance dates in
    [rebalance_start, rebalance_end], then run_backtest(...) on close_wide
    from backtest_start onward. Returns (positions, result) with the columns
    of the reference functions.
    """
    k = _require()
    index = pd.DatetimeIndex(close_wide.index)
    if panel is None:
        panel = make_panel(close_wide)
    first = 0 if rebalance_start is None else _day(index, rebalance_start, "left")
    last = k.NO_DAY if rebalance_end is None else _day(index, rebalance_end, "right")
    bt_first = 0 if backtest_start is None else _day(index, backtest_start, "left")
    if last < 0:
        raise ValueError("rebalance_end is before the first date")

    p = make_params(params)
    try:
        out = k.run_strategy(panel, p, cost_bps_per_side, first, last, bt_first)
    except ValueError as exc:  # the kernel's std::invalid_argument
        raise ValueError(str(exc)) from None

    tickers = close_wide.columns
    rows = []
    for day, weight, assets in out["positions"]:
        signal = panel.momentum(day, p.lookback_months, p.skip_months)
        vol = panel.filter_volatility(day, p.vol_filter_months)
        for a in assets:
            rows.append((index[day], tickers[a], weight, signal[a], vol[a]))
    positions = pd.DataFrame(rows, columns=["date", "ticker", "weight", "signal", "filter_vol"])

    daily = out["daily"]
    result = pd.DataFrame(
        {
            "nav": daily["nav"],
            "gross_return": daily["gross_return"],
            "cost": daily["cost"],
            "net_return": daily["net_return"],
            "n_positions": daily["n_positions"].astype(np.int64),
        },
        index=pd.DatetimeIndex(index[daily["day"]], name="date"),
    )
    return positions, result


def sweep(
    close_wide: pd.DataFrame,
    grid: Iterable[Mapping],
    cost_bps_per_side: float = 5.0,
    *,
    rebalance_start=None,
    rebalance_end=None,
    backtest_start=None,
) -> pd.DataFrame:
    """
    Metrics (backtest.engine.compute_metrics) for each parameter set in `grid`.

    One row per set, with the parameters followed by the metrics. A set that
    produces no backtest (no rebalance in the window) has NaN metrics and
    n_days = 0.
    """
    k = _require()
    grid = [dict(g) for g in grid]
    index = pd.DatetimeIndex(close_wide.index)
    first = 0 if rebalance_start is None else _day(index, rebalance_start, "left")
    last = k.NO_DAY if rebalance_end is None else _day(index, rebalance_end, "right")
    bt_first = 0 if backtest_start is None else _day(index, backtest_start, "left")
    metrics = k.sweep(
        make_panel(close_wide), [make_params(g) for g in grid],
        cost_bps_per_side, first, last, bt_first,
    )
    table = pd.DataFrame(grid)
    for j, name in enumerate(METRIC_KEYS):
        table[name] = metrics[:, j]
    table["n_days"] = table["n_days"].astype(np.int64)
    return table
