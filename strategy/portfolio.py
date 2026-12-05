"""
Portfolio construction from the risk-adjusted momentum signal.

At each monthly rebalance date:

  1. Take the cross-section of (signal, filter_vol) across all tickers
     with valid values at that date (NaN rows are excluded).
  2. Drop the top `vol_filter_pct` highest filter_vol names (the
     low-volatility filter step).
  3. Within survivors, rank by `signal` and select the top `top_pct`.
  4. Equal-weight the picks; cap each weight at `max_weight`. If the
     cap binds, weights sum to less than 1 (i.e., the residual is
     implicit cash). For our parameters the cap effectively never
     binds — it is there as a defensive guardrail.
  5. Long-only, no leverage.

Output is a long-format DataFrame:
    columns: date, ticker, weight, signal, filter_vol
"""

from __future__ import annotations

import pandas as pd


def monthly_rebalance_dates(date_index: pd.DatetimeIndex) -> pd.DatetimeIndex:
    """Return the last trading day of each calendar month present in the index."""
    s = pd.Series(date_index, index=date_index)
    last_of_month = s.groupby(s.dt.to_period("M")).last()
    return pd.DatetimeIndex(last_of_month.values)


def build_positions(
    signal: pd.DataFrame,
    filter_vol: pd.DataFrame,
    *,
    top_pct: float = 0.20,
    vol_filter_pct: float = 0.20,
    max_weight: float = 0.02,
    min_universe_size: int = 50,
) -> pd.DataFrame:
    """
    Build monthly target portfolios.

    Args:
        signal: wide DataFrame, risk-adjusted momentum.
        filter_vol: wide DataFrame, 12m volatility used for the filter.
        top_pct: keep this fraction of survivors with highest signal.
        vol_filter_pct: drop this fraction of all valid names with
            highest filter_vol.
        max_weight: per-name weight cap.
        min_universe_size: skip a rebalance date if fewer than this
            many tickers have a valid (signal, vol) cross-section.

    Returns:
        long DataFrame with columns [date, ticker, weight, signal, filter_vol]
    """
    if not signal.index.equals(filter_vol.index):
        raise ValueError("signal and filter_vol must share an index")
    if list(signal.columns) != list(filter_vol.columns):
        raise ValueError("signal and filter_vol must share columns")

    rebal_dates = monthly_rebalance_dates(signal.index)
    rows: list[dict] = []

    for date in rebal_dates:
        if date not in signal.index:
            continue
        cross = pd.DataFrame(
            {"signal": signal.loc[date], "filter_vol": filter_vol.loc[date]}
        ).dropna()

        if len(cross) < min_universe_size:
            # Not enough names with valid lookback yet; skip this rebalance.
            continue

        # 1. Low-volatility filter — drop the top vol_filter_pct.
        #    Set vol_filter_pct=0 to disable the filter entirely.
        if vol_filter_pct > 0:
            vol_cutoff = cross["filter_vol"].quantile(1.0 - vol_filter_pct)
            survivors = cross[cross["filter_vol"] < vol_cutoff]
        else:
            survivors = cross

        if len(survivors) < min_universe_size:
            continue

        # 2. Rank survivors by signal, take the top top_pct.
        signal_cutoff = survivors["signal"].quantile(1.0 - top_pct)
        picks = survivors[survivors["signal"] >= signal_cutoff]

        if picks.empty:
            continue

        # 3. Equal weight with cap. Cap effectively never binds here.
        n = len(picks)
        weight = min(1.0 / n, max_weight)

        for ticker, row in picks.iterrows():
            rows.append(
                {
                    "date": date,
                    "ticker": ticker,
                    "weight": weight,
                    "signal": row["signal"],
                    "filter_vol": row["filter_vol"],
                }
            )

    if not rows:
        return pd.DataFrame(columns=["date", "ticker", "weight", "signal", "filter_vol"])

    return pd.DataFrame(rows)
