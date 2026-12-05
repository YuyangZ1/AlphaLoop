"""
The in-sample / out-of-sample split and the lock in front of OOS data.

The split runs on a synthetic cleaned panel in a temporary directory; the
real data directory is never read or written.
"""

from __future__ import annotations

import json

import numpy as np
import pandas as pd
import pytest

from splits import loader
from splits import split as split_mod


@pytest.fixture
def clean_dir(tmp_path, monkeypatch):
    """A synthetic cleaned panel (200 trading days x 3 tickers) in tmp_path."""
    dates = pd.bdate_range("2024-01-01", periods=200)
    tickers = ["AAA", "BBB", "CCC"]
    rng = np.random.default_rng(0)
    wide = pd.DataFrame(
        100 * np.exp(np.cumsum(rng.normal(0, 0.01, (len(dates), len(tickers))), axis=0)),
        index=dates,
        columns=tickers,
    )
    long_df = wide.stack().rename("close").reset_index()
    long_df.columns = ["date", "ticker", "close"]
    wide.to_parquet(tmp_path / "close_wide.parquet")
    long_df.to_parquet(tmp_path / "panel_long.parquet", index=False)

    for mod in (split_mod, loader):
        monkeypatch.setattr(mod, "CLEAN_DIR", tmp_path)
        monkeypatch.setattr(mod, "SPLIT_FILE", tmp_path / "split.json")
    return tmp_path


# ---- The lock -----------------------------------------------------------------

@pytest.mark.parametrize("fn", [loader.load_out_of_sample, loader.load_full_panel])
def test_oos_loaders_refuse_without_acknowledge_lock(fn, monkeypatch):
    # The refusal must happen before any file is opened.
    def no_reads(*args, **kwargs):
        raise AssertionError("OOS data was read before the lock was checked")

    monkeypatch.setattr(pd, "read_parquet", no_reads)
    with pytest.raises(RuntimeError, match="acknowledge_lock=True"):
        fn()
    with pytest.raises(RuntimeError, match="acknowledge_lock=True"):
        fn(acknowledge_lock=False)


# ---- The split ----------------------------------------------------------------

def test_split_is_strictly_before_oos_with_no_overlap(clean_dir):
    split_mod.split(in_sample_frac=0.75)

    _, is_wide = loader.load_in_sample()
    _, oos_wide = loader.load_out_of_sample(acknowledge_lock=True)
    _, full_wide = loader.load_full_panel(acknowledge_lock=True)

    assert is_wide.index.max() < oos_wide.index.min()
    assert len(is_wide.index.intersection(oos_wide.index)) == 0
    assert is_wide.index.append(oos_wide.index).equals(full_wide.index)
    assert len(is_wide) == 150 and len(oos_wide) == 50


def test_split_metadata_matches_the_written_panels(clean_dir):
    split_mod.split(in_sample_frac=0.75)
    meta = json.loads((clean_dir / "split.json").read_text())
    is_long, is_wide = loader.load_in_sample()
    oos_long, oos_wide = loader.load_out_of_sample(acknowledge_lock=True)

    assert meta["in_sample"]["end"] == str(is_wide.index.max().date())
    assert meta["out_of_sample"]["start"] == str(oos_wide.index.min().date())
    assert meta["in_sample"]["n_days"] + meta["out_of_sample"]["n_days"] == meta["all_dates"]["n_days"]
    # The long panels are cut on the same date as the wide panels.
    assert is_long["date"].max() == is_wide.index.max()
    assert oos_long["date"].min() == oos_wide.index.min()


@pytest.mark.parametrize("frac", [0.4, 0.95])
def test_split_rejects_implausible_fractions(clean_dir, frac):
    with pytest.raises(ValueError):
        split_mod.split(in_sample_frac=frac)
