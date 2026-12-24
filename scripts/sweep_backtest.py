"""
In-sample parameter sweep with the C++ backtest kernel.

    python -m scripts.sweep_backtest            # print the Sharpe grid
    python -m scripts.bench_ablation grid --out grid.json
    python -m scripts.bench_ablation scaling --out scaling.json
    python -m scripts.sweep_backtest --export --ablation grid.json --scaling scaling.json
                                                # also write site/data/sweep.json

Runs the full pipeline (signal, portfolio, backtest, metrics) for every
combination of lookback and selection fraction, with every other parameter
frozen as in data/strategy/params_is.json, on the in-sample panel only. The
out-of-sample window is never loaded: it was run once with the frozen
parameters, and a grid searched on it would be a fit to the test set.

Before writing sweep.json, --export runs the Python reference on every set
of the grid and checks the kernel against it: same picks on every rebalance,
and the largest NAV difference. Both go into the file and onto the site.

The speed figures come from the ablation (scripts/bench_ablation.py): the
pandas reference and the production kernel timed in the same interleaved run,
with every variant in between, so the site can show where the speed-up comes
from. `--speed` (the older `scripts.bench_kernel --json` line) is still
accepted for the headline pair alone.

sweep.json holds derived results only (parameters, metrics and timings), like
strategy.json; `check_sweep_payload` enforces that on every export.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import pandas as pd

from backtest import kernel
from splits.loader import load_in_sample

ROOT = Path(__file__).resolve().parent.parent
STRAT_DIR = ROOT / "data" / "strategy"
SITE_DATA = ROOT / "site" / "data"

LOOKBACK_MONTHS = list(range(1, 13))
TOP_PCT = [0.05, 0.10, 0.15, 0.20, 0.25, 0.30, 0.40, 0.50]
COST_BPS = 5.0
METRICS_OUT = ("sharpe", "cagr", "ann_vol", "max_drawdown", "total_return", "n_days")

# Keys sweep.json may contain; anything else fails the export.
SWEEP_KEYS = {
    "top": {"window", "frozen", "axes", "chosen", "metrics", "cells", "speed", "parity", "ablation"},
    "window": {"start", "end", "days"},
    "axes": {"lookback_months", "top_pct"},
    "chosen": {"lookback_months", "top_pct"},
    "cell": set(METRICS_OUT),
    "speed": {"python_ms_per_set", "kernel_ms_per_set", "grid_sets", "python_sets_timed", "machine"},
    "parity": {"sets", "rebalances", "position_rows", "pick_mismatches", "max_nav_rel_diff"},
    "ablation": {"rounds", "variants", "scaling"},
    "variant": {"key", "language", "window", "every_day", "ms_per_set", "stage_ms"},
    "stage_ms": {"signal", "portfolio", "nav"},
    "scaling": {"panel", "lookback_months", "signal_ms"},
    "scaling_panel": {"days", "assets", "month_ends"},
}
# The ablation's variants, in display order (scripts/bench_ablation.py).
ABLATION_VARIANTS = (
    "A", "pandas-prefix-all", "numpy-direct-all", "numpy-direct-me", "numpy-prefix-all", "numpy-prefix-me",
    "cpp-direct-all", "cpp-direct-me", "cpp-prefix-all", "cpp-prefix-me",
)
SCALING_SERIES = ("pandas-rolling", "pandas-prefix", "numpy-direct", "numpy-prefix", "cpp-direct", "cpp-prefix")
REFERENCE, PRODUCTION = "A", "cpp-prefix-me"


def load_in_sample_panel() -> tuple[pd.DataFrame, dict]:
    _, close = load_in_sample()
    base = json.loads((STRAT_DIR / "params_is.json").read_text())
    base = {k: base[k] for k in kernel.PARAM_KEYS}
    return close, base


def grid_from_base(base: dict) -> list[dict]:
    return [dict(base, lookback_months=lb, top_pct=tp) for lb in LOOKBACK_MONTHS for tp in TOP_PCT]


def check_against_reference(close: pd.DataFrame, grid: list[dict], cost_bps: float = COST_BPS) -> dict:
    """Run the Python reference on every set and compare the kernel with it."""
    from backtest.engine import run_backtest
    from strategy.portfolio import build_positions
    from strategy.signal import compute_filter_volatility, compute_risk_adjusted_momentum

    panel = kernel.make_panel(close)
    signals, vols = {}, {}
    out = {"sets": len(grid), "rebalances": 0, "position_rows": 0,
           "pick_mismatches": 0, "max_nav_rel_diff": 0.0}
    for p in grid:
        key = (p["lookback_months"], p["skip_months"])
        if key not in signals:
            signals[key] = compute_risk_adjusted_momentum(close, *key)
        if p["vol_filter_months"] not in vols:
            vols[p["vol_filter_months"]] = compute_filter_volatility(close, p["vol_filter_months"])
        ref_pos = build_positions(
            signals[key], vols[p["vol_filter_months"]], top_pct=p["top_pct"],
            vol_filter_pct=p["vol_filter_pct"], max_weight=p["max_weight"],
            min_universe_size=p["min_universe_size"],
        )
        ref_bt = run_backtest(ref_pos, close, cost_bps)
        k_pos, k_bt = kernel.run_pipeline(close, p, cost_bps, panel=panel)

        ref_picks = list(zip(pd.to_datetime(ref_pos["date"]), ref_pos["ticker"], ref_pos["weight"], strict=True))
        k_picks = list(zip(k_pos["date"], k_pos["ticker"], k_pos["weight"], strict=True))
        # Count rebalance dates whose picks or weights differ in any way.
        dates = sorted(set(d for d, _, _ in ref_picks) | set(d for d, _, _ in k_picks))
        for d in dates:
            if [x for x in ref_picks if x[0] == d] != [x for x in k_picks if x[0] == d]:
                out["pick_mismatches"] += 1
        if list(k_bt.index) != list(ref_bt.index):
            raise SystemExit(f"backtest dates differ for {p}")
        rel = ((k_bt["nav"] - ref_bt["nav"]).abs() / ref_bt["nav"]).max()
        out["max_nav_rel_diff"] = max(out["max_nav_rel_diff"], float(rel))
        out["rebalances"] += len(dates)
        out["position_rows"] += len(ref_pos)
    return out


def _round(v, digits=4):
    return None if pd.isna(v) else round(float(v), digits)


def build_ablation(grid_result: dict, scaling_result: dict) -> dict:
    """The site's part of the ablation: per-set times only."""
    if grid_result["agreement"]["pick_mismatches"]:
        raise SystemExit("the ablation's variants disagree with the reference; not exporting")
    variants = []
    for key in ABLATION_VARIANTS:
        v = grid_result["variants"][key]
        variants.append({
            "key": key, "language": v["language"], "window": v["window"],
            "every_day": v["every_day"], "ms_per_set": v["ms_per_set"],
            "stage_ms": {s: v["stage_ms_per_set"][s] for s in ("signal", "portfolio", "nav")},
        })
    return {
        "rounds": grid_result["rounds"],
        "variants": variants,
        "scaling": {
            "panel": {k: scaling_result["panel"][k] for k in SWEEP_KEYS["scaling_panel"]},
            "lookback_months": scaling_result["lookback_months"],
            "signal_ms": {k: scaling_result["signal_ms"][k] for k in SCALING_SERIES},
        },
    }


def speed_from_ablation(grid_result: dict) -> dict:
    v = grid_result["variants"]
    m = grid_result["machine"]
    return {
        "python_ms_per_set": round(v[REFERENCE]["ms_per_set"], 2),
        "kernel_ms_per_set": round(v[PRODUCTION]["ms_per_set"], 3),
        "grid_sets": grid_result["panel"]["sets"],
        "python_sets_timed": grid_result["panel"]["sets"],
        "machine": f"{m['cpu']}, Python {m['python']}",
    }


def build_payload(close: pd.DataFrame, base: dict, table: pd.DataFrame, speed: dict, parity: dict,
                  ablation: dict) -> dict:
    cells = []
    for lb in LOOKBACK_MONTHS:
        row = []
        for tp in TOP_PCT:
            r = table[(table.lookback_months == lb) & (table.top_pct == tp)].iloc[0]
            row.append({m: (int(r[m]) if m == "n_days" else _round(r[m])) for m in METRICS_OUT})
        cells.append(row)
    payload = {
        "window": {
            "start": str(close.index[0].date()),
            "end": str(close.index[-1].date()),
            "days": int(len(close)),
        },
        "frozen": {k: v for k, v in base.items() if k not in ("lookback_months", "top_pct")}
        | {"cost_bps_per_side": COST_BPS},
        "axes": {"lookback_months": LOOKBACK_MONTHS, "top_pct": TOP_PCT},
        "chosen": {"lookback_months": base["lookback_months"], "top_pct": base["top_pct"]},
        "metrics": list(METRICS_OUT),
        "cells": cells,
        "speed": speed,
        "parity": parity,
        "ablation": ablation,
    }
    check_sweep_payload(payload)
    return payload


def check_sweep_payload(payload: dict) -> None:
    """Fail unless the payload has exactly the allowed, derived fields."""

    def keys_ok(obj, allowed, where):
        extra = set(obj) - allowed
        if extra:
            raise ValueError(f"sweep.json: unexpected keys at {where}: {sorted(extra)}")

    keys_ok(payload, SWEEP_KEYS["top"], "top level")
    keys_ok(payload["window"], SWEEP_KEYS["window"], "window")
    keys_ok(payload["axes"], SWEEP_KEYS["axes"], "axes")
    keys_ok(payload["chosen"], SWEEP_KEYS["chosen"], "chosen")
    allowed_frozen = set(kernel.PARAM_KEYS) - {"lookback_months", "top_pct"} | {"cost_bps_per_side"}
    keys_ok(payload["frozen"], allowed_frozen, "frozen")
    for block in ("speed", "parity"):
        if set(payload.get(block, {})) != SWEEP_KEYS[block]:
            raise ValueError(f"sweep.json: {block} must have exactly {sorted(SWEEP_KEYS[block])}")
    rows, cols = len(payload["axes"]["lookback_months"]), len(payload["axes"]["top_pct"])
    if len(payload["cells"]) != rows or any(len(r) != cols for r in payload["cells"]):
        raise ValueError("sweep.json: cells do not match the axes")
    for row in payload["cells"]:
        for cell in row:
            keys_ok(cell, SWEEP_KEYS["cell"], "cell")
            for k, v in cell.items():
                if v is not None and not isinstance(v, (int, float)):
                    raise ValueError(f"sweep.json: {k} is not a number")
    if payload["chosen"]["lookback_months"] not in payload["axes"]["lookback_months"] or \
            payload["chosen"]["top_pct"] not in payload["axes"]["top_pct"]:
        raise ValueError("sweep.json: the chosen parameters are not on the grid")

    def time_ok(v, where):
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not (0 < v < 1e6):
            raise ValueError(f"sweep.json: {where} is not a positive time")

    ab = payload.get("ablation")
    if ab is None:
        raise ValueError("sweep.json: ablation is missing")
    keys_ok(ab, SWEEP_KEYS["ablation"], "ablation")
    if [v.get("key") for v in ab["variants"]] != list(ABLATION_VARIANTS):
        raise ValueError("sweep.json: ablation variants must be exactly " + ", ".join(ABLATION_VARIANTS))
    for v in ab["variants"]:
        keys_ok(v, SWEEP_KEYS["variant"], "ablation variant")
        keys_ok(v["stage_ms"], SWEEP_KEYS["stage_ms"], "ablation stages")
        time_ok(v["ms_per_set"], f"{v['key']} ms_per_set")
        for stage, t in v["stage_ms"].items():
            time_ok(t, f"{v['key']} {stage}")
    sc = ab["scaling"]
    keys_ok(sc, SWEEP_KEYS["scaling"], "ablation scaling")
    keys_ok(sc["panel"], SWEEP_KEYS["scaling_panel"], "ablation scaling panel")
    if set(sc["signal_ms"]) != set(SCALING_SERIES):
        raise ValueError("sweep.json: scaling series must be exactly " + ", ".join(SCALING_SERIES))
    for name, series in sc["signal_ms"].items():
        if len(series) != len(sc["lookback_months"]):
            raise ValueError(f"sweep.json: scaling series {name} does not match its axis")
        for t in series:
            time_ok(t, f"scaling {name}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--export", action="store_true", help="write site/data/sweep.json")
    ap.add_argument("--ablation", help="JSON from `python -m scripts.bench_ablation grid --out ...`")
    ap.add_argument("--scaling", help="JSON from `python -m scripts.bench_ablation scaling --out ...`")
    ap.add_argument("--speed", type=str, default=None,
                    help="override the headline pair with `python -m scripts.bench_kernel --json`")
    args = ap.parse_args()
    if args.export and not (args.ablation and args.scaling):
        ap.error("--export needs --ablation and --scaling (python -m scripts.bench_ablation)")

    close, base = load_in_sample_panel()
    table = kernel.sweep(close, grid_from_base(base), COST_BPS)
    pd.set_option("display.width", 200)
    print(f"In-sample Sharpe, {close.index[0].date()} to {close.index[-1].date()} "
          f"(frozen: {base['lookback_months']}-month lookback, top {base['top_pct']:.0%})")
    print(table.pivot(index="lookback_months", columns="top_pct", values="sharpe").round(2))

    if args.export:
        print("checking the kernel against the Python reference on every set...")
        parity = check_against_reference(close, grid_from_base(base))
        print(f"  {parity}")
        if parity["pick_mismatches"]:
            raise SystemExit("the kernel and the reference disagree; not exporting")
        grid_result = json.loads(Path(args.ablation).read_text())
        ablation = build_ablation(grid_result, json.loads(Path(args.scaling).read_text()))
        speed = json.loads(args.speed) if args.speed else speed_from_ablation(grid_result)
        payload = build_payload(close, base, table, speed, parity, ablation)
        path = SITE_DATA / "sweep.json"
        path.write_text(json.dumps(payload, indent=1) + "\n")
        print(f"wrote {path.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
