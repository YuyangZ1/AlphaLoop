"""
The strategy against SPY, and its returns broken down by Fama-French factors.

Inputs are daily simple returns indexed by trading day:

    strategy   net returns from the backtest (data/strategy/backtest_*.parquet)
    spy        SPY's daily return over the same days
    factors    MKT, SMB, HML, RMW, CMA, MOM and RF (attribution.factors)

Every strategy day must have factor data: a missing day raises instead of
being dropped. The first day of each backtest is left out of the regressions:
the portfolio is bought at that day's close, so its return that day is the
entry cost alone and carries no exposure to that day's factors.

Factor models (excess returns over RF on the left):

    capm      MKT
    ff3       MKT, SMB, HML
    ff5_mom   MKT, SMB, HML, RMW, CMA, MOM

Decomposition. With an intercept, OLS residuals average zero, so the mean
excess return splits exactly into alpha plus one term per factor:

    mean(r - RF) = alpha + sum_k beta_k * mean(f_k)

Each term is reported annualized (x 252), as in the rest of the project.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from attribution.regression import ols_newey_west

TRADING_DAYS = 252

MODELS = {
    "capm": ("CAPM", ["MKT"]),
    "ff3": ("Fama-French 3", ["MKT", "SMB", "HML"]),
    "ff5_mom": ("Fama-French 5 + momentum", ["MKT", "SMB", "HML", "RMW", "CMA", "MOM"]),
}

FACTOR_NAMES = {
    "MKT": "Market",
    "SMB": "Size",
    "HML": "Value",
    "RMW": "Profitability",
    "CMA": "Investment",
    "MOM": "Momentum",
}


def spy_total_returns(close: pd.Series, dividends: pd.Series | None = None) -> pd.Series:
    """Daily total return: (close_t + dividend_t) / close_{t-1} - 1.

    `dividends` maps ex-dividend dates to cash per share. A dividend whose
    ex-date is not a trading day in `close` raises, so none is lost.
    """
    close = close.sort_index()
    div = pd.Series(0.0, index=close.index)
    if dividends is not None and len(dividends):
        unknown = dividends.index.difference(close.index)
        if len(unknown):
            raise ValueError(f"ex-dividend dates not in the price series: {list(unknown)}")
        div = div.add(dividends.groupby(level=0).sum(), fill_value=0.0)
    return ((close + div) / close.shift(1) - 1.0).iloc[1:]


def align(strategy: pd.Series, other: pd.DataFrame | pd.Series, what: str):
    """`other` on the strategy's days; raises if any day is missing."""
    missing = strategy.index.difference(other.index)
    if len(missing):
        raise ValueError(f"{what} has no data for {len(missing)} strategy days, first {missing[0].date()}")
    return other.loc[strategy.index]


def regression_sample(strategy: pd.Series) -> pd.Series:
    """The strategy's returns without the first day (entry cost only)."""
    return strategy.iloc[1:]


def factor_model(strategy: pd.Series, factors: pd.DataFrame, model: str) -> dict:
    """Regress the strategy's excess returns on one factor model."""
    label, cols = MODELS[model]
    f = align(strategy, factors, "factor data")
    y = strategy - f["RF"]
    res = ols_newey_west(y, f[cols])

    means = f[cols].mean()
    contributions = {c: float(res.params[c] * means[c] * TRADING_DAYS) for c in cols}
    alpha_ann = float(res.params["alpha"] * TRADING_DAYS)
    return {
        "id": model,
        "label": label,
        "n_days": res.n,
        "lags": res.lags,
        "alpha_ann": alpha_ann,
        "alpha_t": float(res.tvalues["alpha"]),
        "r2": float(res.r2),
        "adj_r2": float(res.adj_r2),
        "loadings": {c: {"beta": float(res.params[c]), "t": float(res.tvalues[c])} for c in cols},
        "excess_return_ann": float(y.mean() * TRADING_DAYS),
        "contributions": contributions,
        "resid_vol_ann": float(res.resid.std(ddof=len(cols) + 1) * np.sqrt(TRADING_DAYS)),
    }


def compare_with_spy(strategy: pd.Series, spy: pd.Series, rf: pd.Series) -> dict:
    """Return, risk and capture figures for the strategy against SPY.

    Both are measured from the close of the backtest's first day, when the
    portfolio is bought: the same holding period, and the same base as the
    total return on the site (NAV last / NAV first - 1).
    """
    spy = align(strategy, spy, "SPY")
    rf = align(strategy, rf, "the risk-free rate")
    r, m = regression_sample(strategy), spy.iloc[1:]
    rf1 = rf.iloc[1:]

    active = r - m
    te = float(active.std(ddof=1) * np.sqrt(TRADING_DAYS))
    up, down = m > 0, m < 0
    beta = ols_newey_west(r - rf1, (m - rf1).to_frame("SPY"))

    total = float((1.0 + r).prod() - 1.0)
    spy_total = float((1.0 + m).prod() - 1.0)
    return {
        "total_return": total,
        "spy_total_return": spy_total,
        "excess_total_return": total - spy_total,
        "ann_return": float(r.mean() * TRADING_DAYS),
        "spy_ann_return": float(m.mean() * TRADING_DAYS),
        "ann_vol": float(r.std(ddof=1) * np.sqrt(TRADING_DAYS)),
        "spy_ann_vol": float(m.std(ddof=1) * np.sqrt(TRADING_DAYS)),
        "beta": float(beta.params["SPY"]),
        "beta_t": float(beta.tvalues["SPY"]),
        "alpha_ann": float(beta.params["alpha"] * TRADING_DAYS),
        "alpha_t": float(beta.tvalues["alpha"]),
        "correlation": float(np.corrcoef(r, m)[0, 1]),
        "tracking_error": te,
        "information_ratio": float(active.mean() * TRADING_DAYS / te) if te > 0 else float("nan"),
        "up_capture": float(r[up].mean() / m[up].mean()),
        "down_capture": float(r[down].mean() / m[down].mean()),
        "n_days": int(len(r)),
    }


def spy_nav(strategy: pd.Series, spy: pd.Series) -> pd.Series:
    """SPY growth of 1.0 on the strategy's days, starting at the first day's close."""
    s = align(strategy, spy, "SPY").copy()
    s.iloc[0] = 0.0
    return (1.0 + s).cumprod()


def attribute(strategy: pd.Series, spy: pd.Series, factors: pd.DataFrame) -> dict:
    """Everything for one backtest window."""
    sample = regression_sample(strategy)
    return {
        "vs_spy": compare_with_spy(strategy, spy, factors["RF"]),
        "models": [factor_model(sample, factors, m) for m in MODELS],
    }


def attribute_pooled(windows: list[pd.Series], factors: pd.DataFrame) -> list[dict]:
    """Factor models on several windows' regression samples stacked together.

    Only the regressions are pooled: the windows are separate runs, so a
    compounded return across them would not describe any real holding period.
    """
    sample = pd.concat([regression_sample(w) for w in windows])
    if sample.index.has_duplicates or not sample.index.is_monotonic_increasing:
        raise ValueError("windows overlap or are out of order")
    return [factor_model(sample, factors, m) for m in MODELS]
