"""
Factor attribution of the backtests: the strategy against SPY, and its returns
broken down by the Fama-French five factors plus momentum.

    python -m scripts.attribution --fetch      # download factors and SPY into data/
    python -m scripts.attribution              # print the report
    python -m scripts.attribution --export     # also write reports/attribution.json

Inputs, all local and not committed:
    data/strategy/backtest_{is,oos}.parquet   the frozen backtests (daily NAV)
    data/factors/*.zip                        Kenneth R. French Data Library, daily
    data/benchmark/spy.parquet                SPY daily closes (Massive, split-adjusted)
    data/benchmark/spy_dividends.parquet      SPY cash dividends by ex-date (Massive)

SPY's return includes its dividends. The strategy's does not: the price panel
is split-adjusted only, so the comparison and the
alphas below lean against the strategy by about its holdings' dividend yield.

The export writes derived results only: SPY as a growth-of-1 series, return
and risk figures, regression coefficients and t-statistics. No price, dividend
or factor value is written; `check_attribution_payload` enforces this.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

import pandas as pd

from attribution import analysis, factors as ff

ROOT = Path(__file__).resolve().parent.parent
STRAT_DIR = ROOT / "data" / "strategy"
FACTOR_DIR = ROOT / "data" / "factors"
BENCH_DIR = ROOT / "data" / "benchmark"
REPORT_FILE = ROOT / "reports" / "attribution.json"   # local, git-ignored

WINDOWS = {"is": "In-sample", "oos": "Out-of-sample"}
# The second out-of-sample window, once it has run.
if (STRAT_DIR / "backtest_oos2.parquet").exists():
    WINDOWS["oos2"] = "Second out-of-sample"
SPY_FETCH_START = "2025-01-01"   # Massive's free tier serves the last two years
NAV_DECIMALS = 5
DECIMALS = 6


# --------------------------------------------------------------------------
# Data
# --------------------------------------------------------------------------

def fetch(end: str) -> None:
    """Download the factor files and SPY's closes and dividends."""
    import requests

    from fetcher.fetch_massive import BASE_URL, _fetch_one, _load_api_key

    session = requests.Session()
    ff.download(FACTOR_DIR, session)
    print(f"factors  -> {FACTOR_DIR}")

    key = _load_api_key()
    bars = _fetch_one("SPY", SPY_FETCH_START, end, key, session)
    if bars.empty:
        raise RuntimeError("Massive returned no SPY bars")
    BENCH_DIR.mkdir(parents=True, exist_ok=True)
    bars.to_parquet(BENCH_DIR / "spy.parquet", index=False)

    dividend_params: dict[str, str | int] = {"ticker": "SPY", "ex_dividend_date.gte": SPY_FETCH_START,
                                             "ex_dividend_date.lte": end, "limit": 1000, "apiKey": key}
    r = session.get(
        f"{BASE_URL}/v3/reference/dividends",
        params=dividend_params,
        timeout=30,
    )
    r.raise_for_status()
    rows = [{"ex_date": d["ex_dividend_date"], "cash_amount": float(d["cash_amount"])}
            for d in r.json().get("results") or []]
    pd.DataFrame(rows, columns=["ex_date", "cash_amount"]).to_parquet(
        BENCH_DIR / "spy_dividends.parquet", index=False)
    print(f"SPY      -> {BENCH_DIR} ({len(bars)} days, {len(rows)} dividends)")


def load_strategy() -> dict[str, pd.Series]:
    """Daily returns implied by each backtest's NAV.

    The engine applies a rebalance cost as nav * (1 + gross) * (1 - cost), so
    the NAV-implied return differs slightly from its `net_return` column
    (gross - cost) on rebalance days. The NAV is what the site and
    compute_metrics use, so the attribution uses it too. The first day's
    return is the NAV's move from 1.0, the entry cost.
    """
    out = {}
    for wid in WINDOWS:
        bt = pd.read_parquet(STRAT_DIR / f"backtest_{wid}.parquet")
        nav = bt["nav"].astype(float)
        s = nav / nav.shift(1, fill_value=1.0) - 1.0
        s.index = pd.DatetimeIndex(pd.to_datetime(bt.index), name="date").as_unit("ns")
        out[wid] = s
    return out


def load_spy() -> pd.Series:
    bars = pd.read_parquet(BENCH_DIR / "spy.parquet")
    close = pd.Series(bars["close"].to_numpy(float),
                      index=pd.DatetimeIndex(pd.to_datetime(bars["date"]), name="date").as_unit("ns"))
    div = pd.read_parquet(BENCH_DIR / "spy_dividends.parquet")
    div = pd.Series(div["cash_amount"].to_numpy(float),
                    index=pd.DatetimeIndex(pd.to_datetime(div["ex_date"]), name="date").as_unit("ns"))
    div = div[div.index <= close.index[-1]]
    return analysis.spy_total_returns(close, div)


def load_factors() -> tuple[pd.DataFrame, str | None]:
    f, vintage = ff.load_factors(FACTOR_DIR)
    f.index = f.index.as_unit("ns")
    return f, vintage


# --------------------------------------------------------------------------
# Report
# --------------------------------------------------------------------------

def run() -> dict:
    strategy = load_strategy()
    spy = load_spy()
    factors, vintage = load_factors()
    windows = {}
    for wid, label in WINDOWS.items():
        # The French library is published with a lag of a month or two: a
        # window that runs past its last day is attributed up to that day.
        s = strategy[wid].loc[:factors.index[-1]]
        windows[wid] = {
            "label": label,
            "start": s.index[0],
            "end": s.index[-1],
            **analysis.attribute(s, spy, factors),
            "spy_nav": analysis.spy_nav(s, spy),
            "dates": s.index,
        }
    pooled = analysis.attribute_pooled([strategy[w].loc[:factors.index[-1]] for w in WINDOWS], factors)
    return {"windows": windows, "pooled": pooled, "vintage": vintage,
            "factor_end": factors.index[-1],
            "is_variants": in_sample_variants(factors, strategy["is"])}


IS_VARIANTS = {
    "strategy": "Return over volatility (the strategy)",
    "return_only": "Return only",
    "low_vol_only": "Low volatility only",
}


def in_sample_variants(factors: pd.DataFrame, frozen: pd.Series) -> list[dict]:
    """Where the non-momentum tilts come from, on in-sample data only.

    The strategy ranks by 6-1 return divided by volatility. Two variants rank
    by each ingredient alone, with every other parameter frozen: if the
    return-only portfolio shows the same tilts, they come from which stocks
    were winning, not from dividing by volatility. The out-of-sample window
    is not touched.
    """
    import numpy as np

    from backtest.engine import run_backtest
    from splits.loader import load_in_sample
    from strategy.portfolio import build_positions
    from strategy.signal import (
        TRADING_DAYS_PER_MONTH, TRADING_DAYS_PER_YEAR,
        compute_filter_volatility, compute_risk_adjusted_momentum,
    )

    p = json.loads((STRAT_DIR / "params_is.json").read_text())
    _, close = load_in_sample()
    L = p["lookback_months"] * TRADING_DAYS_PER_MONTH
    S = p["skip_months"] * TRADING_DAYS_PER_MONTH
    ret = np.exp(np.log(close).diff().rolling(L, min_periods=L).sum().shift(S)) - 1.0
    vol = (close.pct_change(fill_method=None).rolling(L, min_periods=L).std()
           * np.sqrt(TRADING_DAYS_PER_YEAR)).shift(S)
    signal = compute_risk_adjusted_momentum(close, p["lookback_months"], p["skip_months"])
    # The two ingredients must be the ones the strategy divides.
    if not np.allclose((ret / vol).where(signal.notna()), signal, equal_nan=True, rtol=1e-12, atol=0):
        raise ValueError("return / volatility does not reproduce the strategy's signal")
    filter_vol = compute_filter_volatility(close, lookback_months=p["vol_filter_months"])

    out = []
    for vid, sig in (("strategy", signal), ("return_only", ret), ("low_vol_only", -vol)):
        pos = build_positions(sig, filter_vol, top_pct=p["top_pct"], vol_filter_pct=p["vol_filter_pct"],
                              max_weight=p["max_weight"], min_universe_size=p["min_universe_size"])
        nav = run_backtest(pos, close, 5.0)["nav"]
        r = nav / nav.shift(1, fill_value=1.0) - 1.0
        r.index = pd.DatetimeIndex(pd.to_datetime(r.index), name="date").as_unit("ns")
        if vid == "strategy" and not np.allclose(r.to_numpy(), frozen.to_numpy(), rtol=0, atol=1e-12):
            raise ValueError("the rebuilt strategy does not reproduce the frozen in-sample backtest")
        out.append({
            "id": vid,
            "label": IS_VARIANTS[vid],
            "total_return": float(nav.iloc[-1] / nav.iloc[0] - 1.0),
            "model": analysis.factor_model(analysis.regression_sample(r), factors, "ff5_mom"),
        })
    return out


def print_report(res: dict) -> None:
    def pct(v: float) -> str:
        return f"{100 * v:+.2f}%"

    print(f"Factor data: French Data Library, CRSP vintage {res['vintage']}, through {res['factor_end'].date()}")
    blocks = [(w["label"], w) for w in res["windows"].values()] + [("All windows, pooled", None)]
    for label, w in blocks:
        print(f"\n== {label}")
        if w is not None:
            v = w["vs_spy"]
            print(f"  {w['start'].date()} to {w['end'].date()}, {v['n_days']} return days")
            print(f"  total return  strategy {pct(v['total_return'])}  SPY {pct(v['spy_total_return'])}  "
                  f"difference {pct(v['excess_total_return'])}")
            print(f"  beta {v['beta']:.2f} (t {v['beta_t']:.1f})  corr {v['correlation']:.2f}  "
                  f"TE {pct(v['tracking_error'])}  IR {v['information_ratio']:.2f}  "
                  f"capture up {v['up_capture']:.2f} down {v['down_capture']:.2f}")
            models = w["models"]
        else:
            models = res["pooled"]
        for m in models:
            loads = "  ".join(f"{k} {d['beta']:+.2f} ({d['t']:+.1f})" for k, d in m["loadings"].items())
            print(f"  {m['label']:<26} alpha {pct(m['alpha_ann'])} (t {m['alpha_t']:+.2f})  "
                  f"R2 {m['r2']:.2f}  n {m['n_days']}  L {m['lags']}")
            print(f"    {loads}")
            parts = "  ".join(f"{k} {pct(v)}" for k, v in m["contributions"].items())
            print(f"    excess {pct(m['excess_return_ann'])} = alpha {pct(m['alpha_ann'])} + {parts}")
    print("\n== In-sample variants, Fama-French 5 + momentum")
    for v in res["is_variants"]:
        m = v["model"]
        loads = "  ".join(f"{k} {d['beta']:+.2f} ({d['t']:+.1f})" for k, d in m["loadings"].items())
        print(f"  {v['label']:<40} total {pct(v['total_return'])}  alpha {pct(m['alpha_ann'])}  R2 {m['r2']:.2f}")
        print(f"    {loads}")


# --------------------------------------------------------------------------
# Export
# --------------------------------------------------------------------------

ATTRIBUTION_KEYS = {
    "top": {"source", "factors", "models", "windows", "pooled", "is_variants"},
    "is_variant": {"id", "label", "total_return", "model"},
    "source": {"factors", "vintage", "factor_end", "benchmark", "lags_rule", "dividends_note"},
    "factor": {"id", "name"},
    "model_def": {"id", "label", "factors"},
    "window": {"id", "label", "start", "end", "dates", "spy_nav", "vs_spy", "models"},
    "vs_spy": {
        "total_return", "spy_total_return", "excess_total_return", "ann_return",
        "spy_ann_return", "ann_vol", "spy_ann_vol", "beta", "beta_t", "alpha_ann",
        "alpha_t", "correlation", "tracking_error", "information_ratio",
        "up_capture", "down_capture", "n_days",
    },
    "model": {
        "id", "label", "n_days", "lags", "alpha_ann", "alpha_t", "r2", "adj_r2",
        "loadings", "excess_return_ann", "contributions", "resid_vol_ann",
    },
    "loading": {"beta", "t"},
}


def _r(v, d=DECIMALS):
    return round(float(v), d)


def _model_json(m: dict) -> dict:
    out = {}
    for k, v in m.items():
        if k == "loadings":
            out[k] = {f: {"beta": _r(x["beta"]), "t": _r(x["t"])} for f, x in v.items()}
        elif k == "contributions":
            out[k] = {f: _r(x) for f, x in v.items()}
        elif isinstance(v, float):
            out[k] = _r(v)
        else:
            out[k] = v
    return out


def build_payload(res: dict) -> dict:
    windows = []
    for wid, w in res["windows"].items():
        windows.append({
            "id": wid,
            "label": w["label"],
            "start": str(w["start"].date()),
            "end": str(w["end"].date()),
            "dates": [str(d.date()) for d in w["dates"]],
            "spy_nav": [_r(v, NAV_DECIMALS) for v in w["spy_nav"]],
            "vs_spy": {k: (v if isinstance(v, int) else _r(v)) for k, v in w["vs_spy"].items()},
            "models": [_model_json(m) for m in w["models"]],
        })
    payload = {
        "source": {
            "factors": "Kenneth R. French Data Library: 5 factors (2x3) and momentum, daily",
            "vintage": res["vintage"],
            "factor_end": str(res["factor_end"].date()),
            "benchmark": "SPY, total return (dividends reinvested on the ex-date)",
            "lags_rule": "Newey-West, floor(4 (n/100)^(2/9)) lags",
            "dividends_note": "Strategy returns are price returns; SPY and the market factor include dividends.",
        },
        "factors": [{"id": k, "name": v} for k, v in analysis.FACTOR_NAMES.items()],
        "models": [{"id": k, "label": v[0], "factors": v[1]} for k, v in analysis.MODELS.items()],
        "windows": windows,
        "pooled": [_model_json(m) for m in res["pooled"]],
        "is_variants": [{"id": v["id"], "label": v["label"], "total_return": _r(v["total_return"]),
                         "model": _model_json(v["model"])} for v in res["is_variants"]],
    }
    check_attribution_payload(payload)
    return payload


def check_attribution_payload(payload: dict) -> None:
    """Raise ValueError if the payload holds anything beyond derived results."""

    def keys_ok(obj, allowed, where):
        extra = set(obj) - ATTRIBUTION_KEYS[allowed]
        if extra:
            raise ValueError(f"attribution.json: unexpected keys at {where}: {sorted(extra)}")
        if allowed != "loading" and set(ATTRIBUTION_KEYS[allowed]) - set(obj):
            raise ValueError(f"attribution.json: missing keys at {where}: {sorted(ATTRIBUTION_KEYS[allowed] - set(obj))}")

    def finite(v, where):
        if not isinstance(v, (int, float)) or isinstance(v, bool) or not math.isfinite(v):
            raise ValueError(f"attribution.json: {where} is not a finite number")

    keys_ok(payload, "top", "top level")
    keys_ok(payload["source"], "source", "source")
    for f in payload["factors"]:
        keys_ok(f, "factor", "factors")
    known = {f["id"] for f in payload["factors"]}
    for m in payload["models"]:
        keys_ok(m, "model_def", "models")
        if set(m["factors"]) - known:
            raise ValueError(f"attribution.json: model {m['id']} uses unknown factors")

    def check_model(m, where):
        keys_ok(m, "model", where)
        for k in ("alpha_ann", "alpha_t", "r2", "adj_r2", "excess_return_ann", "resid_vol_ann"):
            finite(m[k], f"{where} {k}")
        if not 0 <= m["r2"] <= 1:
            raise ValueError(f"attribution.json: {where} R² outside [0, 1]")
        for f, x in m["loadings"].items():
            keys_ok(x, "loading", f"{where} {f}")
            finite(x["beta"], f"{where} {f} beta")
            finite(x["t"], f"{where} {f} t")
        if set(m["contributions"]) != set(m["loadings"]):
            raise ValueError(f"attribution.json: {where} contributions do not match the loadings")
        # The decomposition must add up (to rounding).
        total = m["alpha_ann"] + sum(m["contributions"].values())
        if abs(total - m["excess_return_ann"]) > 1e-5:
            raise ValueError(f"attribution.json: {where} contributions do not sum to the excess return")

    for w in payload["windows"]:
        keys_ok(w, "window", f"window {w.get('id')}")
        keys_ok(w["vs_spy"], "vs_spy", f"window {w['id']} vs_spy")
        for k, v in w["vs_spy"].items():
            finite(v, f"window {w['id']} {k}")
        if len(w["spy_nav"]) != len(w["dates"]):
            raise ValueError(f"attribution.json: window {w['id']} spy_nav and dates differ in length")
        # A growth-of-1 series, not prices: starts at exactly 1, stays near it.
        if w["spy_nav"][0] != 1.0 or not all(0.3 < v < 3.0 for v in w["spy_nav"]):
            raise ValueError(f"attribution.json: window {w['id']} spy_nav is not a growth-of-1 series")
        for m in w["models"]:
            check_model(m, f"window {w['id']} model {m.get('id')}")
    for v in payload["is_variants"]:
        keys_ok(v, "is_variant", f"variant {v.get('id')}")
        finite(v["total_return"], f"variant {v['id']} total_return")
        check_model(v["model"], f"variant {v['id']} model")
    for m in payload["pooled"]:
        check_model(m, f"pooled model {m.get('id')}")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--fetch", action="store_true", help="download factors and SPY first")
    ap.add_argument("--fetch-end", default="2026-11-30", help="last day of SPY data to fetch")
    ap.add_argument("--export", action="store_true", help=f"write {REPORT_FILE.relative_to(ROOT)}")
    args = ap.parse_args()

    if args.fetch:
        fetch(args.fetch_end)
    res = run()
    print_report(res)
    if args.export:
        payload = build_payload(res)
        REPORT_FILE.parent.mkdir(exist_ok=True)
        REPORT_FILE.write_text(json.dumps(payload, separators=(",", ":")) + "\n")
        print(f"\nwrote {REPORT_FILE.relative_to(ROOT)}", file=sys.stderr)


if __name__ == "__main__":
    main()
