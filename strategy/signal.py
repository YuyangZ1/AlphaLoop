"""
Signal construction for the risk-adjusted momentum strategy.

Two pieces:

  1. Risk-adjusted momentum signal (6-1)
     Cumulative return over t-7m to t-1m, divided by the realized
     volatility over the same window. Skipping the most recent month
     avoids the short-term reversal effect documented in
     Jegadeesh & Titman (1993). Dividing by volatility prevents the
     ranking from being dominated by names that earned their return
     through pure noise.

  2. Filter volatility (12m)
     Annualized daily volatility over the trailing 12 months. Used by
     the portfolio step to drop the highest-vol fifth of names, a
     simplified version of the "low-volatility anomaly" finding
     (Frazzini & Pedersen, Asness et al.).

Both functions take and return wide-format DataFrames (rows = dates,
cols = tickers). Calendar months are approximated as 21 trading days.

A missing price gives a missing return on that day and the next
(`pct_change(fill_method=None)`): no price is carried forward. pandas 2
carried the last price forward by default and pandas 3 does not, so the
choice is written out. It also keeps a delisted name out of the ranking
instead of letting a frozen price look like zero volatility. The C++ kernel
(backtest/kernel.py) follows the same rule.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

TRADING_DAYS_PER_MONTH = 21
TRADING_DAYS_PER_YEAR = 252


def compute_risk_adjusted_momentum(
    close_wide: pd.DataFrame,
    lookback_months: int = 6,
    skip_months: int = 1,
) -> pd.DataFrame:
    """
    Risk-adjusted momentum signal.

    For each date t and ticker:
        mom_ret(t) = exp(sum_{i=t-(L+S)+1}^{t-S} log_return(i)) - 1
        mom_vol(t) = std(daily_return over the same window) * sqrt(252)
        signal(t) = mom_ret(t) / mom_vol(t)

    where L = lookback_months * 21 days, S = skip_months * 21 days.

    Returns a DataFrame of the same shape as `close_wide` (with NaN
    in the first L+S rows where lookback isn't satisfied).
    """
    lookback_days = lookback_months * TRADING_DAYS_PER_MONTH
    skip_days = skip_months * TRADING_DAYS_PER_MONTH

    log_ret = np.log(close_wide).diff()
    # Cumulative log return over [t-(L+S)+1, t-S], implemented as a
    # rolling sum on log returns then shifted by `skip_days`.
    cum_log_ret = log_ret.rolling(lookback_days, min_periods=lookback_days).sum()
    mom_ret = np.exp(cum_log_ret.shift(skip_days)) - 1.0

    # Realized vol over the same lookback window, annualized.
    daily_ret = close_wide.pct_change(fill_method=None)
    mom_vol = (
        daily_ret.rolling(lookback_days, min_periods=lookback_days).std()
        * np.sqrt(TRADING_DAYS_PER_YEAR)
    ).shift(skip_days)

    # Guard against zero / near-zero vol producing absurd signals.
    safe_vol = mom_vol.where(mom_vol > 1e-6, other=np.nan)
    signal = mom_ret / safe_vol
    return signal


def compute_filter_volatility(
    close_wide: pd.DataFrame,
    lookback_months: int = 12,
) -> pd.DataFrame:
    """
    Annualized trailing daily volatility used for the low-vol filter.

    Note: lookback uses the most-recent window with NO skip — we want
    the current riskiness, not a stale one.
    """
    lookback_days = lookback_months * TRADING_DAYS_PER_MONTH
    daily_ret = close_wide.pct_change(fill_method=None)
    vol = daily_ret.rolling(lookback_days, min_periods=lookback_days).std() * np.sqrt(
        TRADING_DAYS_PER_YEAR
    )
    return vol
