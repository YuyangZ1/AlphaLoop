"""
The second out-of-sample window (splits/forward.py) and its one-shot run
(scripts/second_oos.py).

Everything runs on synthetic bars in a temporary directory; the real
data/forward/ and data/strategy/ directories are never read or written.
"""

from __future__ import annotations

import json

import numpy as np
import pandas as pd
import pytest

from scripts import second_oos
from splits import forward

FIRST = {"start": "2025-12-05", "end": "2026-06-05"}
PARAMS = {"lookback_months": 6, "skip_months": 1, "vol_filter_months": 12, "top_pct": 0.2,
          "vol_filter_pct": 0.0, "max_weight": 0.02, "min_universe_size": 50}


# ---- The window -----------------------------------------------------------------

@pytest.mark.parametrize("as_of, end", [
    ("2026-11-30", "2026-11-30"),   # as_of is a month's last session
    ("2026-12-18", "2026-11-30"),   # December is not over
    ("2026-11-27", "2026-10-30"),   # nor is November on the 27th
])
def test_window_starts_after_the_first_and_ends_on_a_completed_month(as_of, end):
    start, last = forward.second_window(FIRST["end"], as_of)
    assert start == pd.Timestamp("2026-06-08")   # 2026-06-05 is a Friday
    assert last == pd.Timestamp(end)


def test_window_skips_a_holiday_after_the_first_end():
    # 2026-07-03 is the observed Independence Day holiday.
    start, _ = forward.second_window("2026-07-02", "2026-09-30")
    assert start == pd.Timestamp("2026-07-06")


def test_window_needs_a_completed_month():
    with pytest.raises(ValueError, match="no complete month"):
        forward.second_window(FIRST["end"], "2026-06-26")


def test_window_must_start_after_the_first_window(monkeypatch):
    monkeypatch.setattr(forward, "split_metadata", lambda: {"out_of_sample": FIRST})
    forward.check_after_first({"start": "2026-06-08"})
    for start in ("2026-06-05", "2026-05-01"):
        with pytest.raises(ValueError, match="not after"):
            forward.check_after_first({"start": start})


# ---- The lock -------------------------------------------------------------------

@pytest.mark.parametrize("fn", [forward.load_forward_panel, forward.load_second_window])
def test_forward_loaders_refuse_without_acknowledge_lock(fn, monkeypatch):
    def no_reads(*args, **kwargs):
        raise AssertionError("forward data was read before the lock was checked")

    monkeypatch.setattr(pd, "read_parquet", no_reads)
    with pytest.raises(RuntimeError, match="acknowledge_lock=True"):
        fn()


# ---- Synthetic forward data -----------------------------------------------------

def _bars(sessions, n_tickers=60, seed=0):
    rng = np.random.default_rng(seed)
    rows = []
    for k in range(n_tickers):
        drift = rng.normal(0.0004, 0.0004)
        close = 100 * np.exp(np.cumsum(rng.normal(drift, 0.015, len(sessions))))
        for d, c in zip(sessions, close, strict=True):
            rows.append({"ticker": f"T{k:02d}", "date": d.date(), "open": c, "high": c, "low": c,
                         "close": c, "volume": 1_000_000, "vwap": c})
    return pd.DataFrame(rows)


@pytest.fixture
def fwd(tmp_path, monkeypatch):
    """data/forward/ and data/strategy/ in tmp_path, with bars from 2024-12-20
    to 2026-12-18 and the frozen parameters."""
    fdir, sdir = tmp_path / "forward", tmp_path / "strategy"
    (fdir / "raw").mkdir(parents=True)
    sdir.mkdir()
    sessions = forward.nyse_sessions("2024-12-20", "2026-12-18")
    bars = _bars(sessions)
    for t, g in bars.groupby("ticker"):
        g.to_parquet(fdir / "raw" / f"{t}.parquet", index=False)
    (sdir / "params_oos.json").write_text(json.dumps({"mode": "oos", **PARAMS}))
    # The research panel holds 60 of the 61 downloaded tickers.
    bars61 = _bars(sessions, n_tickers=61)
    extra = bars61[bars61["ticker"] == "T60"]
    extra.to_parquet(fdir / "raw" / "T60.parquet", index=False)
    pd.DataFrame(columns=[f"T{k:02d}" for k in range(60)]).to_parquet(tmp_path / "research_wide.parquet")
    monkeypatch.setattr(second_oos, "RESEARCH_WIDE", tmp_path / "research_wide.parquet")

    monkeypatch.setattr(forward, "FORWARD_DIR", fdir)
    monkeypatch.setattr(forward, "RAW_DIR", fdir / "raw")
    monkeypatch.setattr(forward, "CLEAN_DIR", fdir / "clean")
    monkeypatch.setattr(forward, "WINDOW_FILE", fdir / "window.json")
    monkeypatch.setattr(forward, "split_metadata", lambda: {"out_of_sample": FIRST})
    monkeypatch.setattr(second_oos, "split_metadata", lambda: {"out_of_sample": FIRST})
    monkeypatch.setattr(second_oos, "STRAT_DIR", sdir)
    monkeypatch.setattr(second_oos, "PARAMS_FILE", sdir / "params_oos.json")
    monkeypatch.setattr(second_oos, "REPRODUCE_FILE", fdir / "reproduce.json")
    return tmp_path


def test_build_writes_the_window_and_drops_data_after_as_of(fwd):
    second_oos.build("2026-11-30")
    meta = forward.window()
    assert (meta["start"], meta["end"]) == ("2026-06-08", "2026-11-30")
    assert meta["n_days"] == len(forward.nyse_sessions("2026-06-08", "2026-11-30"))
    _, wide = forward.load_forward_panel(acknowledge_lock=True)
    assert wide.index[-1] == pd.Timestamp("2026-11-30")   # bars after as_of are not used
    assert wide.shape[1] == 60                              # T60 is not in the research panel
    assert "T60" not in wide.columns


def test_positions_use_lookback_before_the_window_and_stay_inside_it(fwd):
    second_oos.build("2026-11-30")
    _, wide = forward.load_forward_panel(acknowledge_lock=True)
    pos = second_oos.positions_for(wide, PARAMS, "2026-06-08", "2026-11-30")
    dates = sorted(pos["date"].unique())
    # One rebalance per month-end inside the window, the first on 2026-06-30:
    # the window alone is shorter than the lookback, so these need the
    # history before it.
    assert [pd.Timestamp(d).strftime("%Y-%m-%d") for d in dates] == [
        "2026-06-30", "2026-07-31", "2026-08-31", "2026-09-30", "2026-10-30", "2026-11-30"]
    # Top 20% of 60 names, equal weight under the 2% cap.
    assert (pos.groupby("date")["ticker"].count() == 12).all()
    assert np.allclose(pos["weight"], min(1 / 12, PARAMS["max_weight"]))


def test_run_writes_the_result_once_and_then_refuses(fwd, monkeypatch):
    second_oos.build("2026-11-30")
    second_oos.run()
    sdir = second_oos.STRAT_DIR
    bt = pd.read_parquet(sdir / "backtest_oos2.parquet")
    assert bt.index[0] == pd.Timestamp("2026-06-30")
    assert bt.index[-1] == pd.Timestamp("2026-11-30")
    assert json.loads((sdir / "params_oos2.json").read_text()) == {"mode": "oos2", **PARAMS}

    # A second run is refused before any data is loaded.
    def no_loads(*args, **kwargs):
        raise AssertionError("the forward panel was loaded for a repeated run")

    monkeypatch.setattr(forward, "load_forward_panel", no_loads)
    with pytest.raises(SystemExit, match="not repeated"):
        second_oos.run()


def test_run_uses_the_frozen_parameters(fwd):
    second_oos.build("2026-11-30")
    params = json.loads((second_oos.PARAMS_FILE).read_text())
    params["top_pct"] = 0.5
    second_oos.PARAMS_FILE.write_text(json.dumps(params))
    second_oos.run()
    pos = pd.read_parquet(second_oos.STRAT_DIR / "positions_oos2.parquet")
    assert (pos.groupby("date")["ticker"].count() == 30).all()
