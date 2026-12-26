"""
Robustness statistics (docs/ROBUSTNESS.md): Sharpe precision, deflated
Sharpe, minimum track record, bootstrap, and cost sensitivity.

Formulas are checked against values worked out by hand and against
simulation; the cost helpers against the backtest engine on a small panel.
"""

from __future__ import annotations

import math

import numpy as np
import pandas as pd
import pytest

from backtest import costs as bc
from backtest import significance as sg
from backtest.engine import run_backtest


def normal_returns(n=2520, sr_annual=1.0, seed=1):
    rng = np.random.default_rng(seed)
    daily_vol = 0.01
    return pd.Series(rng.normal(sr_annual / sg.ANNUAL * daily_vol, daily_vol, n))


# --------------------------------------------------------------------------
# Significance
# --------------------------------------------------------------------------

def test_moments_of_a_known_series():
    m = sg.moments([0.01, -0.01, 0.02, -0.02, 0.03])
    r = np.array([0.01, -0.01, 0.02, -0.02, 0.03])
    assert m["sr"] == pytest.approx(r.mean() / r.std(ddof=1))
    assert m["n"] == 5
    assert m["skew"] == pytest.approx(0.0 + ((r - r.mean()) ** 3).mean() / r.std(ddof=0) ** 3)


def test_the_sharpe_matches_compute_metrics():
    from backtest.engine import compute_metrics

    r = normal_returns(300)
    nav = pd.concat([pd.Series([1.0]), (1 + r).cumprod()], ignore_index=True)
    assert sg.moments(r)["sr"] * sg.ANNUAL == pytest.approx(compute_metrics(nav)["sharpe"])


def test_standard_error_reduces_to_the_normal_formula():
    # Normal returns: skew 0, kurtosis 3 -> SE = sqrt((1 + SR^2/2) / (n - 1)).
    r = normal_returns(5000, seed=3)
    m = sg.moments(r)
    expected = math.sqrt((1 - m["skew"] * m["sr"] + (m["kurt"] - 1) / 4 * m["sr"] ** 2) / (m["n"] - 1)) * sg.ANNUAL
    assert sg.sharpe_se(r) == pytest.approx(expected)
    assert sg.sharpe_se(r) == pytest.approx(math.sqrt((1 + m["sr"] ** 2 / 2) / (m["n"] - 1)) * sg.ANNUAL, rel=0.02)


def test_fat_tails_widen_the_interval():
    # A daily Sharpe of about 0.5, where the kurtosis term (kurt - 1)/4 · SR² matters.
    rng = np.random.default_rng(5)
    normal = pd.Series(rng.normal(0.005, 0.01, 2000))
    fat = pd.Series(rng.standard_t(4, 2000) * 0.01 / math.sqrt(2) + 0.005)
    _, lo_n, hi_n = sg.sharpe_interval(normal)
    _, lo_f, hi_f = sg.sharpe_interval(fat)
    assert sg.moments(fat)["kurt"] > sg.moments(normal)["kurt"]
    assert (hi_f - lo_f) / sg.sharpe_se(fat) == pytest.approx((hi_n - lo_n) / sg.sharpe_se(normal))
    assert sg.sharpe_se(fat) > sg.sharpe_se(normal) * 1.05


def test_the_interval_covers_the_true_sharpe_about_95_percent_of_the_time():
    hits = 0
    for seed in range(400):
        r = normal_returns(252, sr_annual=1.0, seed=seed)
        _, lo, hi = sg.sharpe_interval(r)
        hits += lo <= 1.0 <= hi
    assert 0.92 <= hits / 400 <= 0.98


def test_psr_is_one_half_at_the_observed_sharpe_and_rises_below_it():
    r = normal_returns(500)
    sr = sg.moments(r)["sr"] * sg.ANNUAL
    assert sg.psr(r, sr) == pytest.approx(0.5)
    assert sg.psr(r, sr - 1) > 0.5 > sg.psr(r, sr + 1)


def test_expected_max_sharpe_grows_with_the_number_of_trials():
    rng = np.random.default_rng(7)
    s = rng.normal(0, 0.3, 96)
    assert sg.expected_max_sharpe(s, 10) < sg.expected_max_sharpe(s, 96) < sg.expected_max_sharpe(s, 1000)
    # By simulation: the mean maximum of N standard normals, scaled by the spread.
    sims = rng.normal(0, 1, (20_000, 96)).max(axis=1).mean()
    assert sg.expected_max_sharpe(s) == pytest.approx(s.std(ddof=1) * sims, rel=0.02)


def test_deflated_sharpe_is_the_psr_at_the_luck_threshold():
    r = normal_returns(500)
    trials = np.linspace(0.5, 2.5, 96)
    d = sg.deflated_sharpe(r, trials)
    assert d["n_trials"] == 96
    assert d["dsr"] == pytest.approx(sg.psr(r, d["threshold"]))
    assert d["dsr"] < sg.psr(r, 0.0)


def test_minimum_track_record_makes_the_psr_reach_the_level():
    r = normal_returns(500, sr_annual=1.5)
    days = sg.min_track_record(r, 0.0, 0.95)
    m = sg.moments(r)
    z = (m["sr"]) * math.sqrt(days - 1) / math.sqrt(1 - m["skew"] * m["sr"] + (m["kurt"] - 1) / 4 * m["sr"] ** 2)
    assert z == pytest.approx(1.6448536, rel=1e-6)
    assert sg.min_track_record(-r, 0.0) == math.inf


def test_bootstrap_interval_is_reproducible_and_near_the_formula():
    r = normal_returns(1000, seed=11)
    a = sg.bootstrap_sharpe(r, reps=2000, seed=3)
    assert a == sg.bootstrap_sharpe(r, reps=2000, seed=3)
    _, lo, hi = sg.sharpe_interval(r)
    assert a[0] == pytest.approx(lo, abs=0.25) and a[1] == pytest.approx(hi, abs=0.25)


@pytest.mark.parametrize("bad", [[0.01, 0.02], [0.01] * 10])
def test_too_short_or_flat_returns_are_refused(bad):
    with pytest.raises(ValueError):
        sg.moments(bad)


# --------------------------------------------------------------------------
# Costs
# --------------------------------------------------------------------------

@pytest.fixture
def panel():
    rng = np.random.default_rng(2)
    days = pd.bdate_range("2025-01-01", periods=130)
    close = pd.DataFrame(100 * np.exp(np.cumsum(rng.normal(0.0008, 0.01, (130, 6)), axis=0)),
                         index=days, columns=[f"T{i}" for i in range(6)])
    month_ends = close.groupby(close.index.to_period("M")).tail(1).index[:-1]
    rows = []
    for k, d in enumerate(month_ends):
        for t in close.columns[k % 3: k % 3 + 3]:
            rows.append({"date": d, "ticker": t, "weight": 1 / 3})
    return pd.DataFrame(rows), close


def test_returns_at_match_the_engine(panel):
    pos, close = panel
    nav = run_backtest(positions=pos, close_wide=close, cost_bps_per_side=12.0)["nav"]
    pd.testing.assert_series_equal(bc.returns_at(pos, close, 12.0), nav.pct_change().dropna())


def test_higher_costs_lower_the_return(panel):
    pos, close = panel
    curve = bc.sensitivity({"w": lambda c: bc.returns_at(pos, close, c)}, [0, 5, 20, 50])["w"]
    assert curve == sorted(curve, reverse=True)
    assert curve[0] > curve[-1]


def test_breakeven_cost_brings_the_return_to_zero(panel):
    pos, close = panel

    def total(c):
        return bc.total_return(bc.returns_at(pos, close, c))

    b = bc.breakeven_cost(total)
    assert b is not None and 0 < b < 5000
    assert total(b - 1) > 0 > total(b + 1)


def test_breakeven_cost_edge_cases():
    assert bc.breakeven_cost(lambda c: -0.01 - c) is None
    assert bc.breakeven_cost(lambda c: 1.0, high=100) == 100
    assert bc.breakeven_cost(lambda c: 0.5 - c / 100) == pytest.approx(50, abs=0.05)
