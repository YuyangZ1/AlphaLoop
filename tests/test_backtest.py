"""Backtest engine: NAV, drift, transaction costs and metrics, checked by hand."""

from __future__ import annotations

import pandas as pd
import pytest

from backtest.engine import compute_metrics, equal_weight_benchmark, run_backtest

COST = 5.0 / 10_000  # 5 bps per side


def _positions(rows):
    return pd.DataFrame(rows, columns=["date", "ticker", "weight"]).assign(
        date=lambda d: pd.to_datetime(d["date"])
    )


@pytest.fixture
def prices():
    # Day 0 is the day before the first rebalance; A and B both move into day 1.
    idx = pd.to_datetime(["2024-01-01", "2024-01-02", "2024-01-03", "2024-01-04"])
    return pd.DataFrame({"A": [80.0, 100.0, 110.0, 121.0], "B": [120.0, 100.0, 100.0, 90.0]}, index=idx)


def test_nav_drift_and_costs_match_hand_calculation(prices):
    pos = _positions([
        ("2024-01-02", "A", 0.5), ("2024-01-02", "B", 0.5),
        ("2024-01-04", "A", 0.5), ("2024-01-04", "B", 0.5),
    ])
    bt = run_backtest(pos, prices, cost_bps_per_side=5.0)

    # Day 1: rebalance from cash into 50/50, turnover 1.0.
    nav1 = 1.0 * (1 - 1.0 * COST)
    # Day 2: A +10%, B flat.
    g2 = 0.5 * 0.10
    nav2 = nav1 * (1 + g2)
    wa, wb = 0.5 * 1.10 / (1 + g2), 0.5 / (1 + g2)
    # Day 3: A +10%, B -10%, then rebalance back to 50/50.
    g3 = wa * 0.10 + wb * -0.10
    wa, wb = wa * 1.10 / (1 + g3), wb * 0.90 / (1 + g3)
    turnover3 = abs(0.5 - wa) + abs(0.5 - wb)
    nav3 = nav2 * (1 + g3) * (1 - turnover3 * COST)

    assert list(bt.index) == list(prices.index[1:])
    assert bt["nav"].tolist() == pytest.approx([nav1, nav2, nav3], rel=1e-12)
    assert bt["cost"].tolist() == pytest.approx([COST, 0.0, turnover3 * COST], rel=1e-12)
    assert bt["n_positions"].tolist() == [2, 2, 2]


def test_weights_set_at_a_close_earn_nothing_that_day(prices):
    # Prices jump into the first rebalance day; a portfolio formed at that
    # close must not be credited with the jump.
    pos = _positions([("2024-01-02", "A", 1.0)])
    bt = run_backtest(pos, prices, cost_bps_per_side=0.0)
    assert bt["gross_return"].iloc[0] == 0.0
    assert bt["gross_return"].iloc[1] == pytest.approx(0.10)


def test_exited_names_stop_contributing(prices):
    pos = _positions([("2024-01-02", "A", 0.5), ("2024-01-02", "B", 0.5),
                      ("2024-01-03", "A", 1.0)])
    bt = run_backtest(pos, prices, cost_bps_per_side=0.0)
    assert bt["n_positions"].tolist() == [2, 1, 1]
    assert bt["gross_return"].iloc[2] == pytest.approx(0.10)   # B's -10% not held


def test_empty_or_disjoint_positions_are_rejected(prices):
    with pytest.raises(ValueError):
        run_backtest(_positions([]), prices)
    with pytest.raises(ValueError):
        run_backtest(_positions([("2030-01-31", "A", 1.0)]), prices)


def test_metrics_on_a_known_nav():
    nav = pd.Series([1.0, 1.1, 0.99, 1.2])
    m = compute_metrics(nav)
    assert m["total_return"] == pytest.approx(0.2)
    assert m["max_drawdown"] == pytest.approx(0.99 / 1.1 - 1)
    assert m["hit_rate"] == pytest.approx(2 / 3)
    assert m["n_days"] == 3


def test_equal_weight_benchmark_starts_at_one_and_averages_returns(prices):
    bench = equal_weight_benchmark(prices, "2024-01-02")
    assert bench["nav"].iloc[0] == 1.0
    assert bench["nav"].iloc[1] == pytest.approx(1 + (0.10 + 0.0) / 2)
