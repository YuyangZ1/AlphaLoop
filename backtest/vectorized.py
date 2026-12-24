"""
The research pipeline in vectorized numpy, for the speed-up ablation.

The pandas reference (strategy/signal.py, strategy/portfolio.py,
backtest/engine.py) is the specification, as it is for the C++ kernel
(backtest/kernel.py). This module computes the same positions and the same
daily NAV with numpy arrays and no per-day Python loop, so that the ablation
(scripts/bench_ablation.py) can separate three things the original 260x
comparison changed at once:

  - the language: pandas, numpy, C++;
  - how a rolling window is computed: summed from its returns (``direct``,
    O(window length) per window) or as a difference of running sums
    (``prefix``, O(1) per window);
  - which days are computed: every day of the panel (``every_day=True``, as
    the reference's rolling matrices do) or only the month-end rebalance days.

Every combination must give the reference's rebalance dates, tickers and
weights exactly, and its NAV to 1e-12 (tests/test_vectorized.py). Arithmetic
that decides a pick follows the reference: quantiles go through
``np.percentile(values, q * 100)`` as pandas does, and the prefix variance is
the C++ kernel's formula, operation for operation.

Covers the whole-panel case that the parameter sweep runs; the rebalance and
backtest windows of backtest.kernel.run_pipeline are not implemented here.
"""

from __future__ import annotations

import time
from collections.abc import Mapping
from dataclasses import dataclass

import numpy as np
import pandas as pd
from numpy.lib.stride_tricks import sliding_window_view

DAYS_PER_MONTH = 21
DAYS_PER_YEAR = 252
SQRT_YEAR = np.sqrt(DAYS_PER_YEAR)
WINDOW_METHODS = ("prefix", "direct")
# Rows of windows materialized at once by the direct method, to bound memory.
DIRECT_CHUNK = 32

PARAM_DEFAULTS = {
    "lookback_months": 6, "skip_months": 1, "vol_filter_months": 12,
    "top_pct": 0.20, "vol_filter_pct": 0.20, "max_weight": 0.02, "min_universe_size": 50,
}


@dataclass
class NumpyPanel:
    """Arrays derived once per panel; none depends on the strategy parameters."""

    dates: pd.DatetimeIndex
    tickers: pd.Index
    ret: np.ndarray        # days x assets; NaN on day 0 and around a missing price
    log_ret: np.ndarray    # days x assets; same NaN pattern
    ret0: np.ndarray       # ret with NaN as 0 (the backtest's fillna(0))
    month_end: np.ndarray  # bool per day: the last day of its month in the panel
    # Running sums, days + 1 rows (row d sums returns into days 0..d-1); a
    # missing return adds 0 and is counted in run_missing. None unless built
    # with prefix=True.
    run_log: np.ndarray | None = None
    run_ret: np.ndarray | None = None
    run_sq: np.ndarray | None = None
    run_missing: np.ndarray | None = None

    @property
    def days(self) -> int:
        return self.ret.shape[0]

    @property
    def assets(self) -> int:
        return self.ret.shape[1]


def prepare(close_wide: pd.DataFrame, *, prefix: bool = True) -> NumpyPanel:
    """Returns (and, with prefix=True, running sums) from a wide close panel."""
    if not close_wide.index.is_monotonic_increasing:
        raise ValueError("close_wide must be sorted by date")
    close = close_wide.to_numpy(dtype=np.float64)
    days, assets = close.shape
    ret = np.full((days, assets), np.nan)
    log_ret = np.full((days, assets), np.nan)
    if days > 1:
        ret[1:] = close[1:] / close[:-1] - 1.0
        log_c = np.log(close)
        log_ret[1:] = log_c[1:] - log_c[:-1]
    dates = pd.DatetimeIndex(close_wide.index)
    key = dates.year * 12 + dates.month
    month_end = np.ones(days, dtype=bool)
    month_end[:-1] = key[1:] != key[:-1]
    panel = NumpyPanel(dates, close_wide.columns, ret, log_ret, np.nan_to_num(ret, nan=0.0), month_end)
    if prefix:
        missing = np.isnan(ret)
        zeros = np.zeros((1, assets))
        panel.run_log = np.concatenate([zeros, np.cumsum(np.where(missing, 0.0, log_ret), axis=0)])
        panel.run_ret = np.concatenate([zeros, np.cumsum(panel.ret0, axis=0)])
        panel.run_sq = np.concatenate([zeros, np.cumsum(panel.ret0 * panel.ret0, axis=0)])
        panel.run_missing = np.concatenate(
            [np.zeros((1, assets), dtype=np.int64), np.cumsum(missing, axis=0, dtype=np.int64)]
        )
    return panel


def _params(params: Mapping | None) -> dict:
    out = dict(PARAM_DEFAULTS)
    out.update({k: v for k, v in (params or {}).items() if k in PARAM_DEFAULTS})
    if out["lookback_months"] < 1 or out["skip_months"] < 0 or out["vol_filter_months"] < 1:
        raise ValueError("lookback and filter windows must be at least one month")
    return out


# ---- Signals ----------------------------------------------------------------

def _prefix_windows(panel: NumpyPanel, last: np.ndarray, length: int):
    """Window sums over returns into days last-length+1 .. last, one row per
    entry of `last` (all >= length). Returns (log, ret, sq, complete)."""
    if panel.run_log is None or panel.run_ret is None or panel.run_sq is None or panel.run_missing is None:
        raise ValueError("the panel was built without running sums, which prefix windows need")
    lo, hi = last - length + 1, last + 1
    complete = panel.run_missing[hi] == panel.run_missing[lo]
    return (panel.run_log[hi] - panel.run_log[lo], panel.run_ret[hi] - panel.run_ret[lo],
            panel.run_sq[hi] - panel.run_sq[lo], complete)


def _prefix_vol(ret_sum, sq_sum, length):
    """The C++ kernel's annualised_vol, operation for operation."""
    var = (sq_sum - ret_sum * ret_sum / float(length)) / float(length - 1)
    return np.sqrt(np.maximum(var, 0.0)) * SQRT_YEAR


def _direct_windows(series: np.ndarray, last: np.ndarray, length: int, *, two_pass: bool):
    """For each entry of `last`, the window of `length` values ending there,
    summed directly: returns the sum, and with two_pass the sample standard
    deviation (ddof=1). NaN anywhere in a window makes its results NaN."""
    view = sliding_window_view(series, length, axis=0)  # (days-length+1, assets, length)
    sums = np.empty((len(last), series.shape[1]))
    stds = np.empty_like(sums) if two_pass else None
    for start in range(0, len(last), DIRECT_CHUNK):
        rows = last[start:start + DIRECT_CHUNK]
        win = view[rows - length + 1]  # copies (k, assets, length), contiguous windows
        s = win.sum(axis=2)
        sums[start:start + len(rows)] = s
        if two_pass:
            assert stds is not None  # allocated above whenever two_pass
            dev = win - (s / length)[:, :, None]
            stds[start:start + len(rows)] = np.sqrt((dev * dev).sum(axis=2) / (length - 1))
    return sums, stds


def signal_rows(panel: NumpyPanel, params: Mapping | None = None, *,
                window: str = "prefix", every_day: bool = False):
    """Signal and filter volatility on each month-end day.

    Returns (days, signal, vol): the month-end day positions and two
    (len(days) x assets) arrays. With every_day=True both are computed for
    every day of the panel first, then the month-end rows are read.
    """
    if window not in WINDOW_METHODS:
        raise ValueError(f"window must be one of {WINDOW_METHODS}")
    p = _params(params)
    month_days = np.flatnonzero(panel.month_end)
    rows = np.arange(panel.days) if every_day else month_days

    L = p["lookback_months"] * DAYS_PER_MONTH
    S = p["skip_months"] * DAYS_PER_MONTH
    F = p["vol_filter_months"] * DAYS_PER_MONTH
    sig = np.full((len(rows), panel.assets), np.nan)
    vol = np.full((len(rows), panel.assets), np.nan)

    # Momentum: the L returns ending S days before the row (returns start on day 1).
    ok = rows - S >= L if L >= 2 else np.zeros(len(rows), dtype=bool)
    if ok.any():
        last = rows[ok] - S
        if window == "prefix":
            log_sum, ret_sum, sq_sum, complete = _prefix_windows(panel, last, L)
            mvol = _prefix_vol(ret_sum, sq_sum, L)
            mvol = np.where(complete, mvol, np.nan)
            log_sum = np.where(complete, log_sum, np.nan)
        else:
            log_sum, _ = _direct_windows(panel.log_ret, last, L, two_pass=False)
            _, std = _direct_windows(panel.ret, last, L, two_pass=True)
            mvol = std * SQRT_YEAR
        with np.errstate(invalid="ignore"):
            good = mvol > 1e-6
        sig[ok] = np.where(good, (np.exp(log_sum) - 1.0) / np.where(good, mvol, 1.0), np.nan)

    # Filter volatility: the F returns ending on the row.
    ok = rows >= F if F >= 2 else np.zeros(len(rows), dtype=bool)
    if ok.any():
        last = rows[ok]
        if window == "prefix":
            _, ret_sum, sq_sum, complete = _prefix_windows(panel, last, F)
            vol[ok] = np.where(complete, _prefix_vol(ret_sum, sq_sum, F), np.nan)
        else:
            _, std = _direct_windows(panel.ret, last, F, two_pass=True)
            vol[ok] = std * SQRT_YEAR

    if every_day:
        sig, vol = sig[month_days], vol[month_days]
    return month_days, sig, vol


# ---- Portfolio ----------------------------------------------------------------

def select_positions(days: np.ndarray, sig: np.ndarray, vol: np.ndarray,
                     params: Mapping | None = None) -> list[tuple[int, float, np.ndarray]]:
    """strategy.portfolio.build_positions on precomputed month-end rows:
    a list of (day, weight, asset positions in column order)."""
    p = _params(params)
    min_size = max(int(p["min_universe_size"]), 0)
    out = []
    for r, day in enumerate(days):
        s, v = sig[r], vol[r]
        cross = ~(np.isnan(s) | np.isnan(v))
        if np.count_nonzero(cross) < min_size:
            continue
        if p["vol_filter_pct"] > 0:
            cutoff = np.percentile(v[cross], (1.0 - p["vol_filter_pct"]) * 100)
            survivors = cross & (v < cutoff)
        else:
            survivors = cross
        if np.count_nonzero(survivors) < min_size:
            continue
        cutoff = np.percentile(s[survivors], (1.0 - p["top_pct"]) * 100)
        picks = np.flatnonzero(survivors & (s >= cutoff))
        if len(picks) == 0:
            continue
        out.append((int(day), min(1.0 / len(picks), p["max_weight"]), picks))
    return out


# ---- Backtest -------------------------------------------------------------------

def run_nav(panel: NumpyPanel, positions: list, cost_bps_per_side: float = 5.0) -> dict:
    """backtest.engine.run_backtest without a per-day loop.

    Between two rebalances the share counts are fixed, so each holding's value
    is its starting weight times its cumulative growth (a cumprod over the
    segment), and cash (1 - sum of weights) stays put. The daily portfolio
    return is the change in their total. Returns arrays day, nav,
    gross_return, cost, net_return, n_positions.
    """
    if not positions:
        raise ValueError("positions are empty")
    cost_rate = cost_bps_per_side / 10000.0
    start = positions[0][0]
    n = panel.days - start
    nav = np.empty(n)
    gross = np.zeros(n)
    cost = np.zeros(n)
    n_pos = np.zeros(n, dtype=np.int64)

    drifted = np.zeros(panel.assets)  # weights at the close before a rebalance
    level = 1.0                       # NAV before the rebalance on that day
    for k, (day, weight, picks) in enumerate(positions):
        target = np.zeros(panel.assets)
        target[picks] = weight
        c = float(np.abs(target - drifted).sum()) * cost_rate
        i = day - start
        cost[i] = c
        nav_k = level * (1.0 - c)
        nav[i] = nav_k
        n_pos[i] = int(np.count_nonzero(target > 1e-9))

        end = positions[k + 1][0] if k + 1 < len(positions) else panel.days - 1
        if end <= day:
            continue
        growth = np.cumprod(1.0 + panel.ret0[day + 1:end + 1][:, picks], axis=0)
        values = weight * growth                       # segment days x picks
        cash = 1.0 - weight * len(picks)
        total = cash + values.sum(axis=1)
        start_total = cash + weight * len(picks)
        prev = np.concatenate([[start_total], total[:-1]])
        seg = slice(i + 1, end - start + 1)
        gross[seg] = total / prev - 1.0
        nav[seg] = nav_k * (total / start_total)
        n_pos[seg] = np.count_nonzero(values / total[:, None] > 1e-9, axis=1)
        drifted = np.zeros(panel.assets)
        drifted[picks] = values[-1] / total[-1]
        level = nav[end - start]
        # A rebalance on `end` overwrites its NAV, cost and count; its gross
        # return is the drift computed here.
    days = np.arange(start, panel.days)
    return {"day": days, "nav": nav, "gross_return": gross, "cost": cost,
            "net_return": gross - cost, "n_positions": n_pos}


def compute_metrics(nav: np.ndarray) -> dict:
    """backtest.engine.compute_metrics on a NAV array."""
    if len(nav) < 2:
        raise ValueError("NAV series too short to compute metrics")
    r = nav[1:] / nav[:-1] - 1.0
    n = len(r)
    n_years = n / DAYS_PER_YEAR
    growth = nav[-1] / nav[0]
    ann_vol = float(np.std(r, ddof=1) * SQRT_YEAR)
    ann_ret = float(r.mean() * DAYS_PER_YEAR)
    return {
        "total_return": float(growth - 1.0),
        "cagr": float(growth ** (1.0 / n_years) - 1.0) if n_years > 0 else 0.0,
        "ann_return": ann_ret,
        "ann_vol": ann_vol,
        "sharpe": ann_ret / ann_vol if ann_vol > 1e-12 else 0.0,
        "max_drawdown": float((nav / np.maximum.accumulate(nav) - 1.0).min()),
        "hit_rate": float((r > 0).mean()),
        "n_days": n,
    }


# ---- Pipelines ------------------------------------------------------------------

def run_timed(panel: NumpyPanel, params: Mapping | None = None, cost_bps_per_side: float = 5.0,
              *, window: str = "prefix", every_day: bool = False):
    """One parameter set; returns (metrics, (signal_s, portfolio_s, nav_s))."""
    t0 = time.perf_counter()
    days, sig, vol = signal_rows(panel, params, window=window, every_day=every_day)
    t1 = time.perf_counter()
    positions = select_positions(days, sig, vol, params)
    t2 = time.perf_counter()
    out = run_nav(panel, positions, cost_bps_per_side)
    metrics = compute_metrics(out["nav"])
    t3 = time.perf_counter()
    return metrics, (t1 - t0, t2 - t1, t3 - t2)


def run_pipeline(close_wide: pd.DataFrame, params: Mapping | None = None,
                 cost_bps_per_side: float = 5.0, *, window: str = "prefix",
                 every_day: bool = False, panel: NumpyPanel | None = None):
    """(positions, result) DataFrames with the reference's columns."""
    if panel is None:
        panel = prepare(close_wide, prefix=window == "prefix")
    days, sig, vol = signal_rows(panel, params, window=window, every_day=every_day)
    positions = select_positions(days, sig, vol, params)
    row_of = {int(d): r for r, d in enumerate(days)}
    rows = []
    for day, weight, picks in positions:
        r = row_of[day]
        for a in picks:
            rows.append((panel.dates[day], panel.tickers[a], weight, sig[r, a], vol[r, a]))
    pos_df = pd.DataFrame(rows, columns=["date", "ticker", "weight", "signal", "filter_vol"])
    out = run_nav(panel, positions, cost_bps_per_side)
    result = pd.DataFrame(
        {k: out[k] for k in ("nav", "gross_return", "cost", "net_return", "n_positions")},
        index=pd.DatetimeIndex(panel.dates[out["day"]], name="date"),
    )
    return pos_df, result


# ---- pandas with running sums (the ablation's one-change step) --------------
#
# The reference's signals with one change: each rolling window is a difference
# of running sums (cumsum) instead of pandas' rolling sum and std. The
# portfolio and the NAV stay the reference's pandas code. Next to the reference
# it isolates the window method inside pandas; next to the numpy variant on
# every day it isolates the language. As in the numpy and C++ variants, the
# running sums depend only on the panel, so they are built once.

@dataclass
class PandasRunning:
    """Running sums through each day (inclusive), as DataFrames shaped like
    the panel. A missing return adds 0 and is counted in `missing`."""
    log: pd.DataFrame
    ret: pd.DataFrame
    sq: pd.DataFrame
    missing: pd.DataFrame


def prepare_pandas(close_wide: pd.DataFrame) -> PandasRunning:
    if not close_wide.index.is_monotonic_increasing:
        raise ValueError("close_wide must be sorted by date")
    log_ret = np.log(close_wide).diff()
    ret = close_wide.pct_change(fill_method=None)
    missing = ret.isna()
    ret0 = ret.fillna(0.0)
    return PandasRunning(
        log=log_ret.where(~missing, 0.0).cumsum(),
        ret=ret0.cumsum(),
        sq=(ret0 * ret0).cumsum(),
        missing=missing.astype(np.int64).cumsum(),
    )


def _pandas_window_vol(run: PandasRunning, length: int):
    """(log sum, annualised vol) of the `length` returns ending on each day;
    NaN where the window is not full or holds a missing return."""
    complete = (run.missing - run.missing.shift(length)) == 0
    ret_sum = run.ret - run.ret.shift(length)
    sq_sum = run.sq - run.sq.shift(length)
    var = (sq_sum - ret_sum * ret_sum / float(length)) / float(length - 1)
    vol = np.sqrt(var.clip(lower=0.0)) * SQRT_YEAR
    log_sum = run.log - run.log.shift(length)
    return log_sum.where(complete), vol.where(complete)


def pandas_prefix_signals(run: PandasRunning, params: Mapping | None = None):
    """(signal, filter_vol) DataFrames, as compute_risk_adjusted_momentum and
    compute_filter_volatility return them, from running sums."""
    p = _params(params)
    L = p["lookback_months"] * DAYS_PER_MONTH
    S = p["skip_months"] * DAYS_PER_MONTH
    F = p["vol_filter_months"] * DAYS_PER_MONTH
    log_sum, mom_vol = _pandas_window_vol(run, L)
    mom_ret = np.exp(log_sum.shift(S)) - 1.0
    mom_vol = mom_vol.shift(S)
    signal = mom_ret / mom_vol.where(mom_vol > 1e-6, other=np.nan)
    _, filter_vol = _pandas_window_vol(run, F)
    return signal, filter_vol
