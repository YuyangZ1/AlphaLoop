"""
The ablation variants against the Python reference.

The speed-up ablation (scripts/bench_ablation.py) times the pipeline in
numpy and in C++, each with two window methods (running sums or each window
summed directly) and with signals computed on every day or only on
month-ends. A timing means nothing unless the variant computes the same
thing, so every variant must give the reference's rebalance dates, tickers
and weights exactly, and its daily NAV and returns to 1e-12.

The C++ variants need the compiled kernel (scripts/build_kernel.sh); without
it those tests skip, except in CI (ALPHALOOP_REQUIRE_KERNEL=1).
"""

from __future__ import annotations

import dataclasses
import os
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from backtest import kernel
from backtest import vectorized as V
from backtest.engine import compute_metrics, run_backtest
from strategy.portfolio import build_positions
from strategy.signal import compute_filter_volatility, compute_risk_adjusted_momentum

RTOL = 1e-12
ROOT = Path(__file__).resolve().parent.parent
VARIANTS = [(w, e) for w in V.WINDOW_METHODS for e in (False, True)]

PARAMS = [
    {},  # the defaults: the frozen strategy's rules
    {"lookback_months": 3, "skip_months": 0, "vol_filter_months": 6, "top_pct": 0.3},
    {"lookback_months": 9, "vol_filter_pct": 0.0, "top_pct": 0.1},
    # A binding cap: 8 picks at most 5% each, so 60% sits in cash.
    {"lookback_months": 2, "vol_filter_months": 3, "top_pct": 0.1, "max_weight": 0.05,
     "min_universe_size": 20},
]


def _panel(seed: int, days: int = 420, n: int = 80) -> pd.DataFrame:
    """Random-walk prices with the gaps real panels have: names that list
    late, a name that delists, and a short trading halt."""
    rng = np.random.default_rng(seed)
    dates = pd.bdate_range("2021-01-04", periods=days)
    vols = rng.uniform(0.008, 0.04, n)
    rets = rng.normal(0.0003, 1.0, (days, n)) * vols
    close = pd.DataFrame(50 * np.exp(np.cumsum(rets, axis=0)), index=dates,
                         columns=[f"T{i:03d}" for i in range(n)])
    close.iloc[:90, 3] = np.nan
    close.iloc[:200, 7] = np.nan
    close.iloc[300:, 11] = np.nan
    close.iloc[250:254, 19] = np.nan
    return close


def _reference(close: pd.DataFrame, p: dict, cost: float = 5.0):
    q = dict(V.PARAM_DEFAULTS, **p)
    sig = compute_risk_adjusted_momentum(close, q["lookback_months"], q["skip_months"])
    vol = compute_filter_volatility(close, q["vol_filter_months"])
    pos = build_positions(sig, vol, top_pct=q["top_pct"], vol_filter_pct=q["vol_filter_pct"],
                          max_weight=q["max_weight"], min_universe_size=q["min_universe_size"])
    return pos, run_backtest(pos, close, cost)


def _picks(pos: pd.DataFrame) -> list:
    return list(zip(pd.to_datetime(pos["date"]), pos["ticker"], pos["weight"], strict=True))


def _assert_same_backtest(got: pd.DataFrame, ref: pd.DataFrame) -> None:
    assert list(got.index) == list(ref.index)
    assert (got["n_positions"].to_numpy() == ref["n_positions"].to_numpy()).all()
    for col in ("nav", "gross_return", "cost", "net_return"):
        np.testing.assert_allclose(got[col].to_numpy(), ref[col].to_numpy(), rtol=RTOL, atol=1e-15,
                                   err_msg=col)


@pytest.mark.parametrize("window,every_day", VARIANTS)
@pytest.mark.parametrize("params", PARAMS)
@pytest.mark.parametrize("seed", [1, 2])
def test_numpy_variant_matches_reference(seed, params, window, every_day):
    close = _panel(seed)
    rpos, rbt = _reference(close, params)
    pos, bt = V.run_pipeline(close, params, window=window, every_day=every_day)
    assert len(rpos) > 0
    assert _picks(pos) == _picks(rpos)
    np.testing.assert_allclose(pos["signal"], rpos["signal"], rtol=RTOL)
    np.testing.assert_allclose(pos["filter_vol"], rpos["filter_vol"], rtol=RTOL)
    _assert_same_backtest(bt, rbt)


def test_cash_is_held_when_the_cap_binds():
    close = _panel(3)
    rpos, rbt = _reference(close, PARAMS[3])
    assert rpos.groupby("date")["weight"].sum().max() < 0.9  # the case is real
    pos, bt = V.run_pipeline(close, PARAMS[3])
    _assert_same_backtest(bt, rbt)


def test_every_day_reads_the_same_rows_as_month_end_only():
    panel = V.prepare(_panel(4))
    for window in V.WINDOW_METHODS:
        d1, s1, v1 = V.signal_rows(panel, window=window, every_day=False)
        d2, s2, v2 = V.signal_rows(panel, window=window, every_day=True)
        assert (d1 == d2).all()
        np.testing.assert_array_equal(s1, s2)
        np.testing.assert_array_equal(v1, v2)


@pytest.mark.parametrize("window", V.WINDOW_METHODS)
@pytest.mark.parametrize("params", PARAMS)
def test_signals_match_reference_on_every_day(params, window):
    """Every day, not just month-ends: the first day a window fills, the day a
    gap leaves it, and every day in between. Treating each day as a month-end
    makes signal_rows return all of them."""
    close = _panel(7)
    q = dict(V.PARAM_DEFAULTS, **params)
    ref_sig = compute_risk_adjusted_momentum(close, q["lookback_months"], q["skip_months"]).to_numpy()
    ref_vol = compute_filter_volatility(close, q["vol_filter_months"]).to_numpy()
    panel = V.prepare(close)
    panel = dataclasses.replace(panel, month_end=np.ones(panel.days, dtype=bool))
    days, sig, vol = V.signal_rows(panel, params, window=window)
    assert (days == np.arange(panel.days)).all()
    for got, ref in ((sig, ref_sig), (vol, ref_vol)):
        assert (np.isnan(got) == np.isnan(ref)).all()
        assert (~np.isnan(ref)).sum() > 0
        np.testing.assert_allclose(got, ref, rtol=1e-11)


@pytest.mark.parametrize("params", PARAMS)
@pytest.mark.parametrize("seed", [1, 7])
def test_pandas_running_sums_match_rolling_on_every_day(seed, params):
    """The ablation's pandas-prefix variant: its signals equal the reference's
    on every day, and the reference's portfolio and NAV code then gives the
    same picks and NAV."""
    close = _panel(seed)
    q = dict(V.PARAM_DEFAULTS, **params)
    sig, vol = V.pandas_prefix_signals(V.prepare_pandas(close), params)
    ref_sig = compute_risk_adjusted_momentum(close, q["lookback_months"], q["skip_months"])
    ref_vol = compute_filter_volatility(close, q["vol_filter_months"])
    for got, ref in ((sig, ref_sig), (vol, ref_vol)):
        assert got.index.equals(ref.index) and got.columns.equals(ref.columns)
        assert (got.isna().to_numpy() == ref.isna().to_numpy()).all()
        np.testing.assert_allclose(got.to_numpy(), ref.to_numpy(), rtol=1e-11)
    rpos, rbt = _reference(close, params)
    pos = build_positions(sig, vol, top_pct=q["top_pct"], vol_filter_pct=q["vol_filter_pct"],
                          max_weight=q["max_weight"], min_universe_size=q["min_universe_size"])
    assert _picks(pos) == _picks(rpos)
    _assert_same_backtest(run_backtest(pos, close, 5.0), rbt)


def test_pandas_running_sums_guard_zero_volatility():
    """A name whose price barely moves has volatility below the 1e-6 guard:
    no signal, as in the reference, rather than a huge one."""
    close = _panel(8)
    close.iloc[:, 5] = 40.0 * (1.0 + 1e-10 * (np.arange(len(close)) % 2))
    q = V.PARAM_DEFAULTS
    sig, _ = V.pandas_prefix_signals(V.prepare_pandas(close))
    ref = compute_risk_adjusted_momentum(close, q["lookback_months"], q["skip_months"])
    assert ref.iloc[:, 5].isna().all()
    assert sig.iloc[:, 5].isna().all()
    assert np.isfinite(sig.to_numpy()[~np.isnan(sig.to_numpy())]).all()


def test_pandas_running_sums_need_sorted_dates():
    with pytest.raises(ValueError):
        V.prepare_pandas(_panel(1).iloc[::-1])


def test_direct_and_prefix_windows_agree():
    panel = V.prepare(_panel(5))
    _, sp, vp = V.signal_rows(panel, window="prefix")
    _, sd, vd = V.signal_rows(panel, window="direct")
    assert (np.isnan(sp) == np.isnan(sd)).all() and (np.isnan(vp) == np.isnan(vd)).all()
    np.testing.assert_allclose(sp, sd, rtol=1e-11)
    np.testing.assert_allclose(vp, vd, rtol=1e-11)


def test_metrics_match_reference():
    close = _panel(6)
    _, rbt = _reference(close, {})
    got = V.compute_metrics(rbt["nav"].to_numpy())
    ref = compute_metrics(rbt["nav"])
    for key, value in ref.items():
        assert got[key] == pytest.approx(value, rel=RTOL, abs=1e-15), key


def test_rejects_unknown_window_and_bad_windows():
    panel = V.prepare(_panel(1))
    with pytest.raises(ValueError):
        V.signal_rows(panel, window="rolling")
    with pytest.raises(ValueError):
        V.signal_rows(panel, {"lookback_months": 0})
    with pytest.raises(ValueError):
        V.run_nav(panel, [])


# ---- C++ variants ---------------------------------------------------------------

needs_kernel = pytest.mark.skipif(
    not kernel.available() and os.getenv("ALPHALOOP_REQUIRE_KERNEL") != "1",
    reason="C++ backtest kernel not built (scripts/build_kernel.sh)",
)


def _cpp_variant(close, params, window, every_day):
    k = kernel._require()
    out = k.run_variant(kernel.make_panel(close), kernel.make_params(params), 5.0, window, every_day)
    picks = [(close.index[d], close.columns[a], w) for d, w, assets in out["positions"] for a in assets]
    daily = out["daily"]
    bt = pd.DataFrame({c: daily[c] for c in ("nav", "gross_return", "cost", "net_return", "n_positions")},
                      index=pd.DatetimeIndex(close.index[daily["day"]], name="date"))
    return picks, bt


@needs_kernel
@pytest.mark.parametrize("window,every_day", VARIANTS)
@pytest.mark.parametrize("params", PARAMS)
def test_cpp_variant_matches_reference(params, window, every_day):
    close = _panel(7)
    rpos, rbt = _reference(close, params)
    picks, bt = _cpp_variant(close, params, window, every_day)
    assert picks == _picks(rpos)
    _assert_same_backtest(bt, rbt)


@needs_kernel
@pytest.mark.parametrize("window,every_day", VARIANTS)
def test_cpp_timed_sweep_equals_the_sweep(window, every_day):
    close = _panel(8)
    grid = [dict(V.PARAM_DEFAULTS, **p) for p in PARAMS]
    k = kernel._require()
    plain = kernel.sweep(close, grid)
    metrics, times = k.sweep_timed(kernel.make_panel(close), [kernel.make_params(g) for g in grid],
                                   5.0, window, every_day)
    np.testing.assert_allclose(metrics[:, 4], plain["sharpe"].to_numpy(), rtol=RTOL)
    assert times.shape == (len(grid), 3) and (times >= 0).all()


@needs_kernel
def test_cpp_rejects_unknown_window():
    k = kernel._require()
    close = _panel(1)
    with pytest.raises(ValueError):
        k.run_variant(kernel.make_panel(close), kernel.make_params({}), 5.0, "rolling", False)


# ---- Real data ----------------------------------------------------------------

REAL = ROOT / "data" / "clean"


@pytest.mark.skipif(not (REAL / "split.json").exists(), reason="research data not present")
def test_every_variant_reproduces_the_frozen_in_sample_parameters():
    import contextlib
    import io

    from scripts.sweep_backtest import load_in_sample_panel

    with contextlib.redirect_stdout(io.StringIO()):
        close, base = load_in_sample_panel()
    rpos, rbt = _reference(close, base)
    for window, every_day in VARIANTS:
        pos, bt = V.run_pipeline(close, base, window=window, every_day=every_day)
        assert _picks(pos) == _picks(rpos)
        _assert_same_backtest(bt, rbt)
        if kernel.available():
            picks, cbt = _cpp_variant(close, base, window, every_day)
            assert picks == _picks(rpos)
            _assert_same_backtest(cbt, rbt)
