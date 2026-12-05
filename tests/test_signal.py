"""
Signal construction. The key property is causality: the signal on date t
may use prices up to t - skip only. Each test perturbs prices in a window
that must not matter and checks the signal on t is bit-for-bit unchanged.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from strategy.signal import (
    TRADING_DAYS_PER_MONTH,
    TRADING_DAYS_PER_YEAR,
    compute_filter_volatility,
    compute_risk_adjusted_momentum,
)

T = 300  # index of the date under test
SKIP = TRADING_DAYS_PER_MONTH  # default skip_months=1


@pytest.fixture
def prices():
    rng = np.random.default_rng(42)
    dates = pd.bdate_range("2020-01-01", periods=400)
    rets = rng.normal(0.0004, 0.015, (len(dates), 6))
    return pd.DataFrame(100 * np.exp(np.cumsum(rets, axis=0)), index=dates,
                        columns=[f"T{i}" for i in range(6)])


def _shock(prices, start, stop):
    """Multiply prices in rows [start, stop) by random factors."""
    shocked = prices.copy()
    rng = np.random.default_rng(7)
    shocked.iloc[start:stop] *= rng.uniform(0.5, 1.5, shocked.iloc[start:stop].shape)
    return shocked


def test_momentum_ignores_future_prices(prices):
    base = compute_risk_adjusted_momentum(prices)
    shocked = compute_risk_adjusted_momentum(_shock(prices, T + 1, len(prices)))
    pd.testing.assert_frame_equal(base.iloc[: T + 1], shocked.iloc[: T + 1])


def test_momentum_ignores_the_skipped_month(prices):
    # Prices in (t - skip, t] are excluded by design (short-term reversal).
    base = compute_risk_adjusted_momentum(prices)
    shocked = compute_risk_adjusted_momentum(_shock(prices, T - SKIP + 1, T + 1))
    pd.testing.assert_series_equal(base.iloc[T], shocked.iloc[T])


def test_momentum_does_use_the_lookback_window(prices):
    # Guard against the two tests above passing because the signal is constant.
    base = compute_risk_adjusted_momentum(prices)
    shocked = compute_risk_adjusted_momentum(_shock(prices, T - SKIP - 50, T - SKIP))
    assert not np.allclose(base.iloc[T], shocked.iloc[T])


def test_momentum_matches_the_formula(prices):
    lookback = 6 * TRADING_DAYS_PER_MONTH
    end = T - SKIP                    # last close in the window
    start = end - lookback            # close before the first return
    window = prices.iloc[start : end + 1]
    daily = window.pct_change().dropna()
    expected_ret = window.iloc[-1] / window.iloc[0] - 1.0
    expected_vol = daily.std() * np.sqrt(TRADING_DAYS_PER_YEAR)

    got = compute_risk_adjusted_momentum(prices).iloc[T]
    np.testing.assert_allclose(got.values, (expected_ret / expected_vol).values, rtol=1e-10)


def test_momentum_is_nan_until_the_lookback_is_filled(prices):
    sig = compute_risk_adjusted_momentum(prices)
    first_valid = 6 * TRADING_DAYS_PER_MONTH + SKIP  # 126 returns need 127 closes, then skip
    assert sig.iloc[:first_valid].isna().all().all()
    assert sig.iloc[first_valid].notna().all()


def test_zero_volatility_gives_nan_not_infinity():
    dates = pd.bdate_range("2020-01-01", periods=200)
    flat = pd.DataFrame({"FLAT": 50.0}, index=dates)
    sig = compute_risk_adjusted_momentum(flat)
    assert sig["FLAT"].isna().all()


def test_filter_volatility_ignores_future_prices(prices):
    base = compute_filter_volatility(prices)
    shocked = compute_filter_volatility(_shock(prices, T + 1, len(prices)))
    pd.testing.assert_frame_equal(base.iloc[: T + 1], shocked.iloc[: T + 1])
