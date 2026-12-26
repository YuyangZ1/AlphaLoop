"""
The second out-of-sample test: the frozen strategy on data that did not exist
when it was frozen (splits/forward.py, docs/ROBUSTNESS.md R-001).

    python -m scripts.second_oos --fetch       # Massive bars into data/forward/raw/
    python -m scripts.second_oos --build       # clean, set the window
    python -m scripts.second_oos --reproduce   # the first window from the new download
    python -m scripts.second_oos --run         # the second window, once

--reproduce runs the first out-of-sample window again from the new download
and compares it with the stored result. It writes nothing under
data/strategy/; it checks that the new download and the old one agree
before the new one is trusted with a test that can only run once.

--run builds the positions with the frozen parameters
(data/strategy/params_oos.json) and backtests them over the second window
only, with the same engine and cost as the first. It refuses to run when a
result exists: the test is not repeated.
"""

from __future__ import annotations

import argparse
import json
import time
from datetime import datetime, timezone
from typing import Any

import numpy as np
import pandas as pd
import requests
from tqdm import tqdm

from backtest.engine import compute_metrics, equal_weight_benchmark, format_metrics, run_backtest
from cleaning.clean import clean_long
from splits import forward
from splits.loader import split_metadata
from strategy.portfolio import build_positions
from strategy.signal import compute_filter_volatility, compute_risk_adjusted_momentum

STRAT_DIR = forward.ROOT / "data" / "strategy"
UNIVERSE_FILE = forward.ROOT / "universe" / "sp500_constituents.csv"
PARAMS_FILE = STRAT_DIR / "params_oos.json"
REPRODUCE_FILE = forward.FORWARD_DIR / "reproduce.json"
RESEARCH_WIDE = forward.ROOT / "data" / "clean" / "close_wide.parquet"
PARAM_KEYS = ("lookback_months", "skip_months", "vol_filter_months", "top_pct",
              "vol_filter_pct", "max_weight", "min_universe_size")
COST_BPS = 5.0


def frozen_params() -> dict:
    p = json.loads(PARAMS_FILE.read_text())
    return {k: p[k] for k in PARAM_KEYS}


# --------------------------------------------------------------------------
# Data
# --------------------------------------------------------------------------

def fetch(start: str, end: str, sleep: float) -> None:
    from fetcher.fetch_massive import _fetch_one, _load_api_key

    key = _load_api_key()
    forward.RAW_DIR.mkdir(parents=True, exist_ok=True)
    tickers = pd.read_csv(UNIVERSE_FILE)["ticker"].tolist()
    todo = [t for t in tickers if not (forward.RAW_DIR / f"{t}.parquet").exists()]
    print(f"Fetching {start} -> {end}: {len(todo)} of {len(tickers)} tickers left")
    session = requests.Session()
    empty = []
    for t in tqdm(todo, desc="fetching"):
        df = _fetch_one(t, start, end, key, session)
        if df.empty:
            empty.append(t)
        else:
            df.to_parquet(forward.RAW_DIR / f"{t}.parquet", index=False)
        time.sleep(sleep)
    (forward.FORWARD_DIR / "fetch.json").write_text(json.dumps({
        "start": start, "end": end, "universe": len(tickers),
        "no_data": sorted(empty), "fetched_at": datetime.now(timezone.utc).isoformat(),
    }, indent=2))
    print(f"Done: {len(todo) - len(empty)} written, {len(empty)} with no data: {', '.join(empty) or 'none'}")


def build(as_of: str) -> None:
    files = sorted(forward.RAW_DIR.glob("*.parquet"))
    if not files:
        raise SystemExit("No bars in data/forward/raw/. Run --fetch first.")
    raw = pd.concat([pd.read_parquet(f) for f in files], ignore_index=True)
    raw["date"] = pd.to_datetime(raw["date"])
    # The universe the strategy was frozen on: the research panel's tickers.
    research = set(pd.read_parquet(RESEARCH_WIDE).columns)
    raw = raw[raw["ticker"].isin(research)]
    raw = raw[raw["date"] <= pd.Timestamp(as_of)]

    sessions = forward.nyse_sessions(raw["date"].min(), as_of)
    panel, dropped = clean_long(raw, sessions)
    panel = panel[["ticker", "date", "open", "high", "low", "close", "volume", "vwap"]]
    wide = panel.pivot(index="date", columns="ticker", values="close").sort_index()
    forward.CLEAN_DIR.mkdir(parents=True, exist_ok=True)
    panel.to_parquet(forward.CLEAN_DIR / "panel_long.parquet", index=False)
    wide.to_parquet(forward.CLEAN_DIR / "close_wide.parquet")

    first = split_metadata()["out_of_sample"]
    start, end = forward.second_window(first["end"], as_of)
    if wide.index[-1] < end:
        raise SystemExit(f"bars end {wide.index[-1].date()}, before the window's end {end.date()}")
    n = int(((wide.index >= start) & (wide.index <= end)).sum())
    meta: dict[str, Any] = {
        "start": str(start.date()), "end": str(end.date()), "n_days": n,
        "first_window": {"start": first["start"], "end": first["end"]},
        "panel": {"start": str(wide.index[0].date()), "end": str(wide.index[-1].date()),
                  "research_tickers": len(research), "tickers": int(wide.shape[1]),
                  "dropped": {t: r for t, r in dropped.items()}},
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    forward.check_after_first(meta)
    forward.WINDOW_FILE.write_text(json.dumps(meta, indent=2))
    gone = "; ".join(f"{t} ({', '.join(r)})" for t, r in dropped.items()) or "none"
    print(f"Panel {meta['panel']['start']} -> {meta['panel']['end']}, {wide.shape[1]} tickers "
          f"({len(dropped)} dropped: {gone})")
    print(f"Second window: {meta['start']} -> {meta['end']} ({n} sessions)")


# --------------------------------------------------------------------------
# Strategy
# --------------------------------------------------------------------------

def positions_for(close: pd.DataFrame, params: dict, start, end) -> pd.DataFrame:
    """Frozen-parameter positions on `close`, kept for rebalances in [start, end]."""
    signal = compute_risk_adjusted_momentum(close, lookback_months=params["lookback_months"],
                                            skip_months=params["skip_months"])
    vol = compute_filter_volatility(close, lookback_months=params["vol_filter_months"])
    pos = build_positions(signal, vol, top_pct=params["top_pct"], vol_filter_pct=params["vol_filter_pct"],
                          max_weight=params["max_weight"], min_universe_size=params["min_universe_size"])
    pos["date"] = pd.to_datetime(pos["date"])
    return pos[(pos["date"] >= pd.Timestamp(start)) & (pos["date"] <= pd.Timestamp(end))].reset_index(drop=True)


def backtest(positions: pd.DataFrame, close: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    result = run_backtest(positions=positions, close_wide=close, cost_bps_per_side=COST_BPS)
    bench = equal_weight_benchmark(close, start_date=result.index[0])
    return result, bench


def reproduce() -> dict:
    """The first window from the new download, against the stored result."""
    params = frozen_params()
    first = split_metadata()["out_of_sample"]
    _, wide = forward.load_forward_panel(acknowledge_lock=True)
    pos = positions_for(wide, params, first["start"], first["end"])
    new, _ = backtest(pos, wide.loc[first["start"]:first["end"]])

    old = pd.read_parquet(STRAT_DIR / "backtest_oos.parquet")
    old_pos = pd.read_parquet(STRAT_DIR / "positions_oos.parquet")
    old_pos["date"] = pd.to_datetime(old_pos["date"])
    picks = []
    for d, g in old_pos.groupby("date"):
        a, b = set(g["ticker"]), set(pos.loc[pos["date"] == d, "ticker"])
        picks.append({"date": str(d.date()), "stored": len(a), "new": len(b), "differ": len(a ^ b)})
    common = old.index.intersection(new.index)
    nav_diff = (new.loc[common, "nav"] / old.loc[common, "nav"] - 1).abs()
    m_old, m_new = compute_metrics(old["nav"]), compute_metrics(new["nav"])
    out = {
        "days": {"stored": len(old), "new": len(new), "common": len(common)},
        "rebalances": picks,
        "max_nav_rel_diff": float(nav_diff.max()),
        "final_nav": {"stored": float(old["nav"].iloc[-1]), "new": float(new["nav"].iloc[-1])},
        "metrics": {k: {"stored": float(m_old[k]), "new": float(m_new[k])}
                    for k in ("total_return", "ann_return", "sharpe", "max_drawdown")},
        "checked_at": datetime.now(timezone.utc).isoformat(),
    }
    REPRODUCE_FILE.write_text(json.dumps(out, indent=2))
    print(json.dumps(out, indent=2))
    return out


def run() -> None:
    out_pos = STRAT_DIR / "positions_oos2.parquet"
    out_bt = STRAT_DIR / "backtest_oos2.parquet"
    if out_pos.exists() or out_bt.exists():
        raise SystemExit(f"{out_bt.name} exists: the second out-of-sample test has run. It is not repeated.")
    params = frozen_params()
    meta = forward.window()
    forward.check_after_first(meta)
    _, wide = forward.load_forward_panel(acknowledge_lock=True)
    pos = positions_for(wide, params, meta["start"], meta["end"])
    if pos.empty:
        raise SystemExit("no rebalance inside the second window")
    result, bench = backtest(pos, forward.load_second_window(acknowledge_lock=True))
    pos.to_parquet(out_pos, index=False)
    result.to_parquet(out_bt)
    (STRAT_DIR / "params_oos2.json").write_text(json.dumps({"mode": "oos2", **params}, indent=2))
    print(f"\nSecond out-of-sample, {result.index[0].date()} -> {result.index[-1].date()} "
          f"({len(result)} days, {pos['date'].nunique()} rebalances)")
    print(format_metrics("strategy", compute_metrics(result["nav"])))
    print(format_metrics("EW benchmark", compute_metrics(bench["nav"])))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--fetch", action="store_true")
    ap.add_argument("--build", action="store_true")
    ap.add_argument("--reproduce", action="store_true")
    ap.add_argument("--run", action="store_true")
    ap.add_argument("--start", default="2024-12-20", help="first day to fetch (Massive's free tier: two years)")
    ap.add_argument("--as-of", default="2026-11-30", help="last day of data used")
    ap.add_argument("--sleep", type=float, default=0.2)
    a = ap.parse_args()
    if a.fetch:
        fetch(a.start, a.as_of, a.sleep)
    if a.build:
        build(a.as_of)
    if a.reproduce:
        reproduce()
    if a.run:
        run()


if __name__ == "__main__":
    np.seterr(all="ignore")
    main()
