"""
Factor attribution of the backtests: the strategy against SPY, and its returns
broken down by the Fama-French five factors plus momentum.

    python -m scripts.attribution --fetch      # download factors and SPY into data/
    python -m scripts.attribution              # print the report
    python -m scripts.attribution --export     # also write site/data/attribution.json

Inputs, all local and not committed:
    data/strategy/backtest_{is,oos}.parquet   the frozen backtests (daily NAV)
    data/factors/*.zip                        Kenneth R. French Data Library, daily
    data/benchmark/spy.parquet                SPY daily closes (Massive, split-adjusted)
    data/benchmark/spy_dividends.parquet      SPY cash dividends by ex-date (Massive)

SPY's return includes its dividends. The strategy's does not: the price panel
is split-adjusted only (docs/ATTRIBUTION.md, A-002), so the comparison and the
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
SITE_FILE = ROOT / "site" / "data" / "attribution.json"

WINDOWS = {"is": "In-sample", "oos": "Out-of-sample"}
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

    r = session.get(
        f"{BASE_URL}/v3/reference/dividends",
        params={"ticker": "SPY", "ex_dividend_date.gte": SPY_FETCH_START,
                "ex_dividend_date.lte": end, "limit": 1000, "apiKey": key},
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
        s = strategy[wid]
        windows[wid] = {
            "label": label,
            "start": s.index[0],
            "end": s.index[-1],
            **analysis.attribute(s, spy, factors),
            "spy_nav": analysis.spy_nav(s, spy),
            "dates": s.index,
        }
    pooled = analysis.attribute_pooled([strategy[w] for w in WINDOWS], factors)
    return {"windows": windows, "pooled": pooled, "vintage": vintage,
            "factor_end": factors.index[-1]}


def print_report(res: dict) -> None:
    pct = lambda v: f"{100 * v:+.2f}%"
    print(f"Factor data: French Data Library, CRSP vintage {res['vintage']}, through {res['factor_end'].date()}")
    blocks = [(w["label"], w) for w in res["windows"].values()] + [("Both windows, pooled", None)]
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


# --------------------------------------------------------------------------
# Export
# --------------------------------------------------------------------------

ATTRIBUTION_KEYS = {
    "top": {"source", "factors", "models", "windows", "pooled"},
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
    for m in payload["pooled"]:
        check_model(m, f"pooled model {m.get('id')}")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--fetch", action="store_true", help="download factors and SPY first")
    ap.add_argument("--fetch-end", default="2026-06-30", help="last day of SPY data to fetch")
    ap.add_argument("--export", action="store_true", help=f"write {SITE_FILE.relative_to(ROOT)}")
    args = ap.parse_args()

    if args.fetch:
        fetch(args.fetch_end)
    res = run()
    print_report(res)
    if args.export:
        payload = build_payload(res)
        SITE_FILE.write_text(json.dumps(payload, separators=(",", ":")) + "\n")
        print(f"\nwrote {SITE_FILE.relative_to(ROOT)}", file=sys.stderr)


if __name__ == "__main__":
    main()
