"""
How the backtest's results depend on the transaction cost.

The backtest charges a cost per side on every rebalance's turnover
(backtest.engine.run_backtest). These helpers rerun the same positions at
other costs and find the cost at which a window's total return reaches zero.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence

import pandas as pd

from backtest.engine import run_backtest


def returns_at(positions: pd.DataFrame, close_wide: pd.DataFrame, cost_bps: float) -> pd.Series:
    """Daily returns of the backtest at `cost_bps` per side, as compute_metrics reads them."""
    nav = run_backtest(positions=positions, close_wide=close_wide, cost_bps_per_side=cost_bps)["nav"]
    return nav.pct_change(fill_method=None).dropna()


def total_return(returns: pd.Series) -> float:
    return float((1.0 + returns).prod() - 1.0)


def breakeven_cost(total_at: Callable[[float], float], *, high: float = 5000.0,
                   tol: float = 0.05) -> float | None:
    """The cost (bps per side) at which `total_at(cost)` falls to zero.

    total_at must decrease with the cost. None when the total return is not
    positive even without costs; `high` when it is still positive there.
    """
    if total_at(0.0) <= 0:
        return None
    if total_at(high) > 0:
        return high
    lo, hi = 0.0, high
    while hi - lo > tol:
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if total_at(mid) > 0 else (lo, mid)
    return (lo + hi) / 2


def sensitivity(windows: dict[str, Callable[[float], pd.Series]],
                costs: Sequence[float]) -> dict[str, list[float]]:
    """Total return of each window at each cost.

    windows maps a name to a function from cost to daily returns; a pooled
    window can concatenate the returns of others.
    """
    return {name: [total_return(fn(c)) for c in costs] for name, fn in windows.items()}
