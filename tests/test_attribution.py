"""
Factor attribution (attribution/): the factor-file parser, OLS with
Newey-West standard errors, the SPY comparison and the return decomposition.

The regression is checked three ways: recovering known coefficients from
simulated data, against a direct loop implementation of the Newey-West
formula, and against statsmodels when it is installed (it is not a project
dependency). The last test runs on the real backtests and factor files and
skips when they are not on disk.
"""

from __future__ import annotations

import io
import zipfile
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from attribution import analysis
from attribution import factors as ff
from attribution.regression import default_lags, newey_west_cov, ols_newey_west

ROOT = Path(__file__).resolve().parent.parent

FIVE_CSV = """This file was created by using the 202609 CRSP database.
The Tbill return is the simple daily rate.

,Mkt-RF,SMB,HML,RMW,CMA,RF
20260601,   0.50,   -0.10,    0.20,    0.00,   -0.30,    0.02
20260602,  -1.25,    0.40,   -0.05,    0.10,    0.15,    0.02
20260603,   0.75,    0.00,    0.10,   -0.20,    0.05,    0.01

  Annual Factors: January-December
,Mkt-RF,SMB,HML,RMW,CMA,RF
2025,  20.00,  1.00,  2.00,  3.00,  4.00,  4.00

Copyright 2026 Eugene F. Fama and Kenneth R. French
"""

MOM_CSV = """This file was created by using the 202609 CRSP database.  It
contains a momentum factor.

,Mom
20260601,   1.10
20260602,  -0.40
20260603,   0.30
20260604,   0.20

Copyright 2026 Eugene F. Fama and Kenneth R. French
"""


def _zip(path: Path, name: str, text: str) -> None:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr(name, text)
    path.write_bytes(buf.getvalue())


# --- factor files -------------------------------------------------------------

def test_parser_reads_the_first_table_in_decimals():
    df = ff.parse_french_csv(FIVE_CSV)
    assert list(df.columns) == ["Mkt-RF", "SMB", "HML", "RMW", "CMA", "RF"]
    assert list(df.index.strftime("%Y-%m-%d")) == ["2026-06-01", "2026-06-02", "2026-06-03"]
    assert df.loc["2026-06-02", "Mkt-RF"] == pytest.approx(-0.0125, abs=1e-15)
    assert df.loc["2026-06-03", "RF"] == pytest.approx(0.0001, abs=1e-15)
    assert ff.vintage(FIVE_CSV) == "202609"


@pytest.mark.parametrize(
    "text, match",
    [
        pytest.param("no header here\n20260601, 1.0\n", "no header", id="no header"),
        pytest.param(",A,B\n20260601, 1.0\n", "1 values, expected 2", id="short row"),
        pytest.param(",A\n20260601, -99.99\n", "missing-value", id="missing marker"),
        pytest.param(",A\n20260602, 1.0\n20260601, 1.0\n", "strictly increasing", id="dates out of order"),
        pytest.param(",A\n\nCopyright\n", "no data rows", id="no rows"),
    ],
)
def test_parser_refuses_unexpected_layouts(text, match):
    with pytest.raises(ValueError, match=match):
        ff.parse_french_csv(text)


def test_load_factors_renames_and_keeps_common_days(tmp_path):
    _zip(tmp_path / ff.FIVE_FACTOR_ZIP, "five.csv", FIVE_CSV)
    _zip(tmp_path / ff.MOMENTUM_ZIP, "mom.csv", MOM_CSV)
    df, vintage = ff.load_factors(tmp_path)
    assert list(df.columns) == ff.FACTOR_COLUMNS
    assert len(df) == 3                      # 2026-06-04 has momentum only
    assert df.loc["2026-06-01", "MOM"] == pytest.approx(0.011)
    assert vintage == "202609"


def test_load_factors_refuses_mixed_vintages(tmp_path):
    _zip(tmp_path / ff.FIVE_FACTOR_ZIP, "five.csv", FIVE_CSV)
    _zip(tmp_path / ff.MOMENTUM_ZIP, "mom.csv", MOM_CSV.replace("202609", "202608"))
    with pytest.raises(ValueError, match="different vintages"):
        ff.load_factors(tmp_path)


# --- regression ---------------------------------------------------------------

def _simulated(n=4000, seed=7):
    rng = np.random.default_rng(seed)
    idx = pd.bdate_range("2020-01-01", periods=n)
    X = pd.DataFrame(rng.normal(0, 0.01, (n, 3)), index=idx, columns=["A", "B", "C"])
    y = 0.0004 + 1.2 * X["A"] - 0.5 * X["B"] + 0.0 * X["C"] + pd.Series(rng.normal(0, 0.002, n), index=idx)
    return y, X


def test_recovers_known_coefficients():
    y, X = _simulated()
    res = ols_newey_west(y, X)
    assert res.params["alpha"] == pytest.approx(0.0004, abs=1e-4)
    assert res.params["A"] == pytest.approx(1.2, abs=0.01)
    assert res.params["B"] == pytest.approx(-0.5, abs=0.01)
    assert abs(res.tvalues["C"]) < 3.5
    assert res.tvalues["A"] > 100
    assert res.lags == default_lags(len(y))
    assert res.resid.mean() == pytest.approx(0.0, abs=1e-13)


def _newey_west_by_loops(A, u, lags):
    """The textbook formula, term by term, independent of the vectorized code."""
    n, k = A.shape
    S = np.zeros((k, k))
    for t in range(n):
        S += u[t] ** 2 * np.outer(A[t], A[t])
    for lag in range(1, lags + 1):
        w = 1 - lag / (lags + 1)
        for t in range(lag, n):
            S += w * u[t] * u[t - lag] * (np.outer(A[t], A[t - lag]) + np.outer(A[t - lag], A[t]))
    B = np.linalg.inv(A.T @ A)
    return B @ S @ B * n / (n - k)


@pytest.mark.parametrize("lags", [0, 1, 4])
def test_newey_west_matches_the_formula(lags):
    y, X = _simulated(n=60, seed=lags)
    res = ols_newey_west(y, X, lags=lags)
    A = np.column_stack([np.ones(len(y)), X.to_numpy()])
    expected = np.sqrt(np.diag(_newey_west_by_loops(A, res.resid.to_numpy(), lags)))
    np.testing.assert_allclose(res.se.to_numpy(), expected, rtol=1e-12)
    np.testing.assert_allclose(newey_west_cov(A, res.resid.to_numpy(), lags),
                               _newey_west_by_loops(A, res.resid.to_numpy(), lags), rtol=1e-12)


def test_matches_statsmodels_when_installed():
    sm = pytest.importorskip("statsmodels.api")
    y, X = _simulated(n=250)
    ours = ols_newey_west(y, X, lags=5)
    ref = sm.OLS(y.to_numpy(), sm.add_constant(X.to_numpy())).fit(
        cov_type="HAC", cov_kwds={"maxlags": 5, "use_correction": True})
    np.testing.assert_allclose(ours.params.to_numpy(), ref.params, rtol=1e-10)
    np.testing.assert_allclose(ours.se.to_numpy(), ref.bse, rtol=1e-10)
    assert ours.r2 == pytest.approx(ref.rsquared, rel=1e-12)
    assert ours.adj_r2 == pytest.approx(ref.rsquared_adj, rel=1e-12)


def test_lag_rule():
    assert [default_lags(n) for n in (50, 107, 110, 217, 1000)] == [3, 4, 4, 4, 6]


def test_regression_refuses_bad_inputs():
    y, X = _simulated(n=30)
    with pytest.raises(ValueError, match="same index"):
        ols_newey_west(y.iloc[1:], X)
    y2 = y.copy()
    y2.iloc[3] = np.nan
    with pytest.raises(ValueError, match="missing"):
        ols_newey_west(y2, X)
    with pytest.raises(ValueError, match="collinear"):
        ols_newey_west(y, X.assign(D=2 * X["A"]))
    with pytest.raises(ValueError, match="observations"):
        ols_newey_west(y.iloc[:4], X.iloc[:4])


# --- SPY and the decomposition --------------------------------------------------

def test_spy_total_return_adds_the_dividend_on_the_ex_date():
    idx = pd.to_datetime(["2026-03-18", "2026-03-19", "2026-03-20"])
    close = pd.Series([100.0, 101.0, 99.5], index=idx)
    div = pd.Series([1.8], index=pd.to_datetime(["2026-03-20"]))
    r = analysis.spy_total_returns(close, div)
    assert list(r.index) == list(idx[1:])
    assert r.iloc[0] == pytest.approx(0.01)
    assert r.iloc[1] == pytest.approx((99.5 + 1.8) / 101.0 - 1)


def test_spy_total_return_refuses_a_dividend_off_the_calendar():
    close = pd.Series([100.0, 101.0], index=pd.to_datetime(["2026-03-19", "2026-03-20"]))
    with pytest.raises(ValueError, match="ex-dividend"):
        analysis.spy_total_returns(close, pd.Series([1.0], index=pd.to_datetime(["2026-03-21"])))


def _factor_panel(n=300, seed=3):
    rng = np.random.default_rng(seed)
    idx = pd.bdate_range("2025-01-01", periods=n)
    f = pd.DataFrame(rng.normal(0.0004, 0.01, (n, 6)), index=idx, columns=ff.FACTOR_COLUMNS[:-1])
    f["RF"] = 0.00016
    return f


def test_decomposition_adds_up_and_finds_the_exposures():
    f = _factor_panel()
    rng = np.random.default_rng(11)
    noise = pd.Series(rng.normal(0, 0.003, len(f)), index=f.index)
    strat = f["RF"] + 0.0003 + 1.1 * f["MKT"] + 0.4 * f["MOM"] + noise
    for model in analysis.MODELS:
        m = analysis.factor_model(strat, f, model)
        assert m["alpha_ann"] + sum(m["contributions"].values()) == pytest.approx(m["excess_return_ann"], abs=1e-12)
        # Excess over the risk-free rate, not the raw return.
        assert m["excess_return_ann"] == pytest.approx((strat - f["RF"]).mean() * 252, abs=1e-15)
    full = analysis.factor_model(strat, f, "ff5_mom")
    assert full["loadings"]["MKT"]["beta"] == pytest.approx(1.1, abs=0.05)
    assert full["loadings"]["MOM"]["beta"] == pytest.approx(0.4, abs=0.05)
    assert full["loadings"]["MOM"]["t"] > 10
    assert full["r2"] > analysis.factor_model(strat, f, "capm")["r2"]


def test_a_missing_factor_day_is_an_error_not_a_dropped_row():
    f = _factor_panel()
    strat = f["MKT"].copy()
    with pytest.raises(ValueError, match="no data for 1 strategy days"):
        analysis.factor_model(strat, f.drop(f.index[10]), "capm")


def test_spy_comparison_on_a_levered_copy():
    f = _factor_panel()
    spy = f["MKT"] + f["RF"]
    strat = 2.0 * spy
    strat.iloc[0] = -0.0005                       # entry cost only on the first day
    v = analysis.compare_with_spy(strat, spy, f["RF"])
    assert v["beta"] == pytest.approx(2.0, rel=1e-9)
    assert v["correlation"] == pytest.approx(1.0, abs=1e-12)
    assert v["up_capture"] == pytest.approx(2.0)
    assert v["down_capture"] == pytest.approx(2.0)
    assert v["n_days"] == len(f) - 1
    # Both totals run from the first day's close: the entry-day return is not counted.
    assert v["total_return"] == pytest.approx((1 + strat.iloc[1:]).prod() - 1)
    assert v["spy_total_return"] == pytest.approx((1 + spy.iloc[1:]).prod() - 1)
    nav = analysis.spy_nav(strat, spy)
    assert nav.iloc[0] == 1.0
    assert nav.iloc[-1] - 1 == pytest.approx(v["spy_total_return"])


def test_capture_is_measured_separately_on_up_and_down_days():
    f = _factor_panel()
    spy = f["MKT"] + f["RF"]
    strat = spy.where(spy > 0, 0.5 * spy)          # full upside, half the downside
    v = analysis.compare_with_spy(strat, spy, f["RF"])
    assert v["up_capture"] == pytest.approx(1.0)
    assert v["down_capture"] == pytest.approx(0.5)


def test_identical_returns_give_no_information_ratio():
    f = _factor_panel()
    spy = f["MKT"] + f["RF"]
    v = analysis.compare_with_spy(spy.copy(), spy, f["RF"])
    assert v["tracking_error"] == 0.0
    assert np.isnan(v["information_ratio"])


def test_first_day_is_left_out_of_the_regressions():
    f = _factor_panel()
    strat = 1.0 * f["MKT"] + f["RF"]
    strat.iloc[0] = 5.0                           # would dominate any regression it entered
    res = analysis.attribute(strat, f["MKT"] + f["RF"], f)
    capm = res["models"][0]
    assert capm["n_days"] == len(f) - 1
    assert capm["loadings"]["MKT"]["beta"] == pytest.approx(1.0, abs=1e-9)


def test_pooled_windows_must_not_overlap():
    f = _factor_panel()
    s = f["MKT"] + f["RF"]
    out = analysis.attribute_pooled([s.iloc[:100], s.iloc[150:]], f)
    assert out[0]["n_days"] == 99 + 149
    with pytest.raises(ValueError, match="overlap"):
        analysis.attribute_pooled([s.iloc[:100], s.iloc[50:150]], f)


# --- real data ------------------------------------------------------------------

REAL = [ROOT / "data" / "strategy" / "backtest_oos.parquet",
        ROOT / "data" / "factors" / ff.FIVE_FACTOR_ZIP,
        ROOT / "data" / "benchmark" / "spy.parquet"]


@pytest.mark.skipif(not all(p.exists() for p in REAL), reason="research data not on disk")
def test_real_backtests_cover_the_factor_and_spy_days():
    from scripts import attribution as script

    res = script.run()
    for wid, w in res["windows"].items():
        bt = pd.read_parquet(ROOT / "data" / "strategy" / f"backtest_{wid}.parquet")
        # A window past the factor data's end is attributed up to that end.
        bt = bt.loc[:res["factor_end"]]
        assert w["vs_spy"]["total_return"] == pytest.approx(bt["nav"].iloc[-1] / bt["nav"].iloc[0] - 1, abs=1e-12)
        assert w["vs_spy"]["n_days"] == len(bt) - 1
        for m in w["models"]:
            assert m["alpha_ann"] + sum(m["contributions"].values()) == pytest.approx(m["excess_return_ann"], abs=1e-12)
    script.check_attribution_payload(script.build_payload(res))
