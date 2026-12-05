"""Monthly portfolio construction: rebalance dates, filters, weights."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from strategy.portfolio import build_positions, monthly_rebalance_dates


def test_rebalance_dates_are_the_last_trading_day_of_each_month():
    idx = pd.DatetimeIndex(["2024-01-30", "2024-01-31", "2024-02-01", "2024-02-28", "2024-03-04"])
    assert list(monthly_rebalance_dates(idx)) == list(
        pd.DatetimeIndex(["2024-01-31", "2024-02-28", "2024-03-04"])
    )


def _cross_section(n=100):
    """One rebalance date; signal = i, filter_vol = (n - i) / 100.

    Higher-index names have the strongest signal but the lowest volatility,
    so the vol filter and the signal ranking pick from opposite ends.
    """
    date = pd.DatetimeIndex(["2024-01-31"])
    tickers = [f"T{i:03d}" for i in range(n)]
    signal = pd.DataFrame([np.arange(n, dtype=float)], index=date, columns=tickers)
    vol = pd.DataFrame([(n - np.arange(n)) / 100.0], index=date, columns=tickers)
    return signal, vol, tickers


def test_drops_high_vol_names_then_takes_top_signal():
    # Reverse the volatility so the highest-signal names are also the most
    # volatile: the filter must remove them before ranking.
    signal, vol, tickers = _cross_section()
    vol.iloc[0] = np.arange(100) / 100.0                     # T099 most volatile
    pos = build_positions(signal, vol, top_pct=0.2, vol_filter_pct=0.2, min_universe_size=10)

    picked = set(pos["ticker"])
    assert picked.isdisjoint(tickers[80:])                   # filtered out on vol
    survivors_signal = signal.iloc[0][tickers[:80]]
    cutoff = survivors_signal.quantile(0.8)
    assert picked == set(survivors_signal[survivors_signal >= cutoff].index)


def test_weights_are_equal_and_sum_to_one():
    signal, vol, _ = _cross_section()
    pos = build_positions(signal, vol, max_weight=1.0, min_universe_size=10)
    assert (pos["weight"] == 1.0 / len(pos)).all()
    assert pos["weight"].sum() == pytest.approx(1.0)


def test_weight_cap_leaves_the_remainder_in_cash():
    signal, vol, _ = _cross_section()
    pos = build_positions(signal, vol, max_weight=0.01, min_universe_size=10)
    assert (pos["weight"] == 0.01).all()
    assert pos["weight"].sum() < 1.0


def test_rebalance_skipped_when_universe_too_small():
    signal, vol, _ = _cross_section(n=40)
    pos = build_positions(signal, vol, min_universe_size=50)
    assert pos.empty
    assert list(pos.columns) == ["date", "ticker", "weight", "signal", "filter_vol"]


def test_names_with_missing_inputs_are_excluded():
    signal, vol, tickers = _cross_section()
    signal.loc[:, tickers[99]] = np.nan                      # best signal, but unknown
    pos = build_positions(signal, vol, vol_filter_pct=0.0, min_universe_size=10)
    assert tickers[99] not in set(pos["ticker"])


def test_misaligned_inputs_are_rejected():
    signal, vol, _ = _cross_section()
    with pytest.raises(ValueError):
        build_positions(signal, vol.iloc[:, ::-1])
