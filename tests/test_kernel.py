"""
The C++ backtest kernel against the Python reference.

The reference (strategy/signal.py, strategy/portfolio.py, backtest/engine.py)
is the specification. On every panel and parameter set below the kernel must
produce the same rebalance dates, the same picks and weights, and the same
daily NAV, returns, costs and position counts.

Picks and weights are compared exactly. Floating-point results are compared
to 1e-12 relative: the kernel sums in a different order from pandas (running
sums instead of rolling windows), which moves the last bits only.

Needs the compiled module (scripts/build_kernel.sh). Without it the tests are
skipped locally; in CI, ALPHALOOP_REQUIRE_KERNEL=1 turns the skip into a
failure.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from backtest import kernel
from backtest.engine import compute_metrics, run_backtest
from strategy.portfolio import build_positions
from strategy.signal import compute_filter_volatility, compute_risk_adjusted_momentum

if not kernel.available():
    msg = "C++ backtest kernel not built (scripts/build_kernel.sh)"
    if os.getenv("ALPHALOOP_REQUIRE_KERNEL") == "1":
        pytest.fail(msg, pytrace=False)
    pytest.skip(msg, allow_module_level=True)

from backtest import _kernel  # noqa: E402

RTOL = 1e-12
ROOT = Path(__file__).resolve().parent.parent


def _panel(seed: int, days: int = 420, n: int = 80) -> pd.DataFrame:
    """Random-walk prices with the gaps real panels have: names that list
    late, a name that delists, and a name with a short trading halt."""
    rng = np.random.default_rng(seed)
    dates = pd.bdate_range("2021-01-04", periods=days)
    vols = rng.uniform(0.008, 0.04, n)
    rets = rng.normal(0.0003, 1.0, (days, n)) * vols
    close = pd.DataFrame(50 * np.exp(np.cumsum(rets, axis=0)), index=dates,
                         columns=[f"T{i:03d}" for i in range(n)])
    close.iloc[:90, 3] = np.nan            # lists late
    close.iloc[:200, 7] = np.nan           # lists much later
    close.iloc[300:, 11] = np.nan          # delists
    close.iloc[250:254, 19] = np.nan       # trading halt
    return close


def _reference(close, p, cost=5.0, rebalance=None, backtest_start=None):
    signal = compute_risk_adjusted_momentum(close, p["lookback_months"], p["skip_months"])
    vol = compute_filter_volatility(close, p["vol_filter_months"])
    pos = build_positions(
        signal, vol, top_pct=p["top_pct"], vol_filter_pct=p["vol_filter_pct"],
        max_weight=p["max_weight"], min_universe_size=p["min_universe_size"],
    )
    if rebalance is not None:
        lo, hi = rebalance
        pos = pos[(pos["date"] >= lo) & (pos["date"] <= hi)].reset_index(drop=True)
    sliced = close if backtest_start is None else close.loc[backtest_start:]
    return pos, run_backtest(pos, sliced, cost)


def _assert_same(kpos, kbt, rpos, rbt):
    cols = ["date", "ticker", "weight"]
    # pandas 2 stores dates in nanoseconds, pandas 3 in microseconds: compare
    # the dates, not their storage unit.
    def norm(df):
        return df[cols].reset_index(drop=True).assign(date=lambda d: pd.to_datetime(d["date"]).astype("datetime64[ns]"))
    pd.testing.assert_frame_equal(norm(kpos), norm(rpos), check_exact=True)
    np.testing.assert_allclose(kpos["signal"], rpos["signal"], rtol=RTOL)
    np.testing.assert_allclose(kpos["filter_vol"], rpos["filter_vol"], rtol=RTOL)
    assert list(kbt.index) == list(rbt.index)
    np.testing.assert_allclose(kbt["nav"], rbt["nav"], rtol=RTOL)
    for col in ("gross_return", "cost", "net_return"):
        np.testing.assert_allclose(kbt[col], rbt[col], rtol=RTOL, atol=1e-15)
    assert kbt["n_positions"].tolist() == rbt["n_positions"].tolist()


PARAMS = [
    dict(lookback_months=6, skip_months=1, vol_filter_months=12, top_pct=0.2,
         vol_filter_pct=0.0, max_weight=0.02, min_universe_size=30),        # frozen strategy, cap binds
    dict(lookback_months=3, skip_months=1, vol_filter_months=6, top_pct=0.3,
         vol_filter_pct=0.2, max_weight=1.0, min_universe_size=30),         # vol filter on
    dict(lookback_months=1, skip_months=0, vol_filter_months=3, top_pct=0.05,
         vol_filter_pct=0.5, max_weight=1.0, min_universe_size=20),         # no skip, small picks
    dict(lookback_months=9, skip_months=2, vol_filter_months=12, top_pct=0.5,
         vol_filter_pct=0.1, max_weight=0.05, min_universe_size=40),
]


@pytest.mark.parametrize("params", PARAMS)
@pytest.mark.parametrize("seed", [1, 2, 3])
def test_full_pipeline_matches_reference(seed, params):
    close = _panel(seed)
    kpos, kbt = kernel.run_pipeline(close, params)
    rpos, rbt = _reference(close, params)
    assert len(rpos) > 0
    _assert_same(kpos, kbt, rpos, rbt)


@pytest.mark.parametrize("seed", [4, 5])
def test_out_of_sample_window_matches_reference(seed):
    # As strategy.run --oos and backtest.run --oos: signals on the full panel,
    # rebalances inside the window, backtest on the panel sliced to it.
    close = _panel(seed, days=480)
    start, end = close.index[360], close.index[-1]
    params = PARAMS[0]
    kpos, kbt = kernel.run_pipeline(close, params, rebalance_start=start,
                                    rebalance_end=end, backtest_start=start)
    rpos, rbt = _reference(close, params, rebalance=(start, end), backtest_start=start)
    assert kpos["date"].min() >= start
    _assert_same(kpos, kbt, rpos, rbt)


def test_delisted_and_halted_names_are_handled_like_the_reference():
    close = _panel(6)
    params = dict(PARAMS[1], min_universe_size=20)
    kpos, _ = kernel.run_pipeline(close, params)
    rpos, _ = _reference(close, params)
    # The delisted name is never picked after its last price, and the halted
    # name is out while its window has a gap.
    delisted = kpos[kpos["ticker"] == "T011"]["date"]
    assert (delisted < close.index[300]).all()
    assert set(map(tuple, kpos[["date", "ticker"]].values)) == set(map(tuple, rpos[["date", "ticker"]].values))


def test_sweep_equals_one_run_per_set_and_the_reference_metrics():
    close = _panel(7)
    grid = [dict(PARAMS[0], lookback_months=lb, top_pct=tp) for lb in (2, 4, 6) for tp in (0.1, 0.3)]
    table = kernel.sweep(close, grid)
    assert list(table.columns[: len(kernel.PARAM_KEYS)]) == list(grid[0].keys())
    for i, p in enumerate(grid):
        _, rbt = _reference(close, p)
        ref = compute_metrics(rbt["nav"])
        for k in ("total_return", "cagr", "ann_return", "ann_vol", "sharpe", "max_drawdown", "hit_rate"):
            assert table.loc[i, k] == pytest.approx(ref[k], rel=1e-10, abs=1e-14), k
        assert table.loc[i, "n_days"] == ref["n_days"]


def test_sweep_marks_impossible_sets_instead_of_failing():
    close = _panel(8)
    table = kernel.sweep(close, [dict(PARAMS[0], min_universe_size=1000), PARAMS[0]])
    assert table.loc[0, "n_days"] == 0 and np.isnan(table.loc[0, "sharpe"])
    assert table.loc[1, "n_days"] > 0


def test_quantile_matches_pandas_bit_for_bit():
    rng = np.random.default_rng(9)
    for n in (1, 2, 3, 7, 50, 93, 371):
        values = rng.normal(size=n)
        for q in (0.0, 0.05, 0.1, 0.2, 0.25, 0.5, 0.7, 0.75, 0.8, 0.9, 0.95, 1.0, 1 - 0.2, 1 - 0.15):
            assert _kernel.quantile_linear(values.tolist(), q) == pd.Series(values).quantile(q), (n, q)


def test_errors_match_the_reference():
    close = _panel(10)
    impossible = dict(PARAMS[0], min_universe_size=1000)
    with pytest.raises(ValueError):
        _reference(close, impossible)
    with pytest.raises(ValueError):
        kernel.run_pipeline(close, impossible)
    with pytest.raises(ValueError):
        kernel.make_panel(close.iloc[::-1])
    bad = close.copy()
    bad.iloc[5, 0] = -1.0
    with pytest.raises(ValueError):
        kernel.make_panel(bad)


# --- Real data (local only: the panels are not in the repository) ----------

CLEAN = ROOT / "data" / "clean"
STRAT = ROOT / "data" / "strategy"
needs_data = pytest.mark.skipif(
    not (CLEAN / "close_wide.parquet").exists() or not (STRAT / "params_is.json").exists(),
    reason="research data not present",
)


@needs_data
def test_reproduces_the_published_in_sample_backtest():
    close = pd.read_parquet(CLEAN / "close_wide_is.parquet")
    params = json.loads((STRAT / "params_is.json").read_text())
    kpos, kbt = kernel.run_pipeline(close, params)
    saved_pos = pd.read_parquet(STRAT / "positions_is.parquet")
    saved_bt = pd.read_parquet(STRAT / "backtest_is.parquet")
    _assert_same(kpos, kbt, saved_pos.assign(date=pd.to_datetime(saved_pos["date"])), saved_bt)


@needs_data
def test_reproduces_the_published_out_of_sample_backtest():
    close = pd.read_parquet(CLEAN / "close_wide.parquet")
    split = json.loads((CLEAN / "split.json").read_text())["out_of_sample"]
    params = json.loads((STRAT / "params_oos.json").read_text())
    kpos, kbt = kernel.run_pipeline(close, params, rebalance_start=split["start"],
                                    rebalance_end=split["end"], backtest_start=split["start"])
    saved_pos = pd.read_parquet(STRAT / "positions_oos.parquet")
    saved_bt = pd.read_parquet(STRAT / "backtest_oos.parquet")
    _assert_same(kpos, kbt, saved_pos.assign(date=pd.to_datetime(saved_pos["date"])), saved_bt)
