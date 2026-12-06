"""
Daily-NAV backtest engine.

Inputs:
    - `positions`: long DataFrame with [date, ticker, weight], one row
                   per holding per rebalance date. Weights sum to 1
                   (or less, if the per-name cap binds) on each date.
    - `close_wide`: wide DataFrame indexed by date, columns are tickers,
                    values are adjusted close prices.

Model:
    1. Constant share counts between rebalances (weights drift with prices).
    2. On each rebalance date, target weights are applied AT THAT DAY'S
       CLOSE. This is a common simplification — it implicitly assumes
       market-on-close execution. The signal that drove the choice does
       NOT use that day's price (the momentum window ends one month
       earlier and the vol filter is normalised before scaling), so this
       is not a forward-look — but it is more optimistic than open-of-T+1
       fills. Document as a known assumption.
    3. Transaction cost = sum(|new_weight - drifted_weight|) * cost_bps_per_side
       charged on each rebalance day. Default 5 bps per side ≈ 10 bps
       round-trip — in line with typical US large-cap retail execution.

Outputs:
    - `nav`: time series of portfolio NAV (starts at 1.0 on first rebal)
    - `gross_return`: daily portfolio return before cost
    - `cost`: cost charged (only non-zero on rebal days)
    - `net_return`: gross_return minus cost
    - `n_positions`: number of holdings at end of day
"""

from __future__ import annotations

import numpy as np
import pandas as pd

TRADING_DAYS_PER_YEAR = 252


def run_backtest(
    positions: pd.DataFrame,
    close_wide: pd.DataFrame,
    cost_bps_per_side: float = 5.0,
) -> pd.DataFrame:
    """
    Simulate the strategy day-by-day.

    Returns a DataFrame indexed by date with columns
        [nav, gross_return, cost, net_return, n_positions]
    """
    if positions.empty:
        raise ValueError("positions DataFrame is empty")

    cost_rate = cost_bps_per_side / 10000.0

    # Pivot positions to wide target-weight matrix; align ticker columns
    # to the price panel; fill missing with 0 (= not held).
    target = (
        positions.pivot(index="date", columns="ticker", values="weight")
        .reindex(columns=close_wide.columns)
        .fillna(0.0)
    )
    target.index = pd.to_datetime(target.index)

    # Only keep rebal dates that exist in the price index
    rebal_dates = target.index.intersection(close_wide.index)
    if len(rebal_dates) == 0:
        raise ValueError(
            "No rebalance dates fall inside the price panel — check that "
            "the positions file and the close_wide panel cover the same "
            "period."
        )

    # Backtest dates: from first rebal date to end of price panel
    start = rebal_dates[0]
    backtest_dates = close_wide.index[close_wide.index >= start]

    daily_ret = close_wide.pct_change(fill_method=None).fillna(0.0)

    weights = pd.Series(0.0, index=close_wide.columns)
    nav = 1.0
    records: list[dict] = []

    for i, date in enumerate(backtest_dates):
        # 1. Mark to market with today's returns (drift current weights).
        ret_today = daily_ret.loc[date]
        gross_ret = float((weights * ret_today).sum())
        nav_after_drift = nav * (1.0 + gross_ret)

        # Update drifted weights for the close of today (before any rebal).
        if 1.0 + gross_ret > 1e-12:
            weights = weights * (1.0 + ret_today) / (1.0 + gross_ret)
        # else: portfolio wiped out, weights stay where they are (degenerate)

        # 2. If today is a rebalance date, swap to the new target.
        cost = 0.0
        if date in target.index:
            new_w = target.loc[date]
            turnover = float((new_w - weights).abs().sum())
            cost = turnover * cost_rate
            nav_after_cost = nav_after_drift * (1.0 - cost)
            weights = new_w.copy()
            nav = nav_after_cost
        else:
            nav = nav_after_drift

        net_ret = gross_ret - cost
        n_pos = int((weights > 1e-9).sum())

        records.append(
            {
                "date": date,
                "nav": nav,
                "gross_return": gross_ret,
                "cost": cost,
                "net_return": net_ret,
                "n_positions": n_pos,
            }
        )

    return pd.DataFrame(records).set_index("date")


def compute_metrics(nav: pd.Series) -> dict:
    """Headline performance metrics from a NAV series."""
    nav = nav.dropna()
    if len(nav) < 2:
        raise ValueError("NAV series too short to compute metrics")
    daily_ret = nav.pct_change(fill_method=None).dropna()
    n_days = len(daily_ret)
    n_years = n_days / TRADING_DAYS_PER_YEAR

    total_return = float(nav.iloc[-1] / nav.iloc[0] - 1.0)
    cagr = float((nav.iloc[-1] / nav.iloc[0]) ** (1.0 / n_years) - 1.0) if n_years > 0 else 0.0
    ann_vol = float(daily_ret.std() * np.sqrt(TRADING_DAYS_PER_YEAR))
    ann_ret = float(daily_ret.mean() * TRADING_DAYS_PER_YEAR)
    sharpe = ann_ret / ann_vol if ann_vol > 1e-12 else 0.0

    rolling_max = nav.cummax()
    drawdown = nav / rolling_max - 1.0
    max_dd = float(drawdown.min())

    # Hit rate of positive days
    hit_rate = float((daily_ret > 0).mean())

    return {
        "total_return": total_return,
        "cagr": cagr,
        "ann_return": ann_ret,
        "ann_vol": ann_vol,
        "sharpe": sharpe,
        "max_drawdown": max_dd,
        "hit_rate": hit_rate,
        "n_days": n_days,
    }


def equal_weight_benchmark(
    close_wide: pd.DataFrame,
    start_date: pd.Timestamp,
) -> pd.DataFrame:
    """
    Daily-rebalanced equal-weight benchmark across every ticker in
    `close_wide`. Returns a DataFrame indexed by date with column 'nav'.

    Daily rebalancing is the cleanest reference: it isolates the average
    cross-sectional return without introducing turnover cost noise. It's
    a slightly optimistic benchmark in that sense, but consistent across
    runs and easy to interpret.
    """
    start_date = pd.Timestamp(start_date)
    daily_ret = close_wide.pct_change(fill_method=None).fillna(0.0)
    daily_ret = daily_ret[daily_ret.index >= start_date]
    # Equal-weight cross-sectional mean of returns, ignoring all-NaN rows
    bench_ret = daily_ret.mean(axis=1)
    nav = (1.0 + bench_ret).cumprod()
    # Reset first day to start at 1.0
    nav = nav / nav.iloc[0]
    return pd.DataFrame({"nav": nav})


def format_metrics(name: str, m: dict) -> str:
    """Pretty-printer for compute_metrics output."""
    return (
        f"{name:20s}  "
        f"CAGR={m['cagr']:7.2%}  "
        f"Vol={m['ann_vol']:6.2%}  "
        f"Sharpe={m['sharpe']:5.2f}  "
        f"MaxDD={m['max_drawdown']:7.2%}  "
        f"Hit={m['hit_rate']:5.2%}  "
        f"Days={m['n_days']:>3d}"
    )
