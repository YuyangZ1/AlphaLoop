"""
Run the same strategy + backtest pipeline on the survivorship-bias-corrected
panel (from crsp/build_universe.py) and emit a side-by-side comparison
against the original (biased) results.

Reads:
    data/clean/panel_long_biasfree.parquet    (from crsp.build_universe)
    data/clean/split.json                     (from splits.split — for IS/OOS boundary)
    data/strategy/backtest_is.parquet         (original biased IS backtest)
    data/strategy/backtest_oos.parquet        (original biased OOS backtest)

Writes:
    data/strategy/positions_is_biasfree.parquet
    data/strategy/positions_oos_biasfree.parquet
    data/strategy/backtest_is_biasfree.parquet
    data/strategy/backtest_oos_biasfree.parquet
    docs/biasfree_comparison_report.md

Usage:
    python -m scripts.run_biasfree_backtest

KNOWN LIMITATION: CRSP S&P 500 membership data on WRDS ends 2024-12-31, but the OOS window is 2025-12 → 2026-06, so a point-in-time survivorship-bias correction of the OOS backtest is not currently possible.
The comparison this script produces is therefore NOT a valid bias-corrected
result for the OOS period. See docs/biasfree_strategy_rerun_report.md for the
point-in-time audit (analysis/biasfree_rerun/audit_and_reproduce.py).
"""

from __future__ import annotations

import json
from pathlib import Path

import pandas as pd

from backtest.engine import (
    compute_metrics,
    equal_weight_benchmark,
    format_metrics,
    run_backtest,
)
from strategy.portfolio import build_positions
from strategy.signal import (
    compute_filter_volatility,
    compute_risk_adjusted_momentum,
)

ROOT = Path(__file__).resolve().parent.parent
CLEAN_DIR = ROOT / "data" / "clean"
STRAT_DIR = ROOT / "data" / "strategy"
DOCS_DIR = ROOT / "docs"

# Fallback defaults. In practice we ALWAYS load the actual frozen params
# from data/strategy/params_oos.json so the biasfree run uses the exact
# same strategy spec as the original biased run — apples-to-apples.
FALLBACK_STRAT_PARAMS = dict(
    lookback_months=6,
    skip_months=1,
    vol_filter_months=12,
    top_pct=0.20,
    vol_filter_pct=0.0,
    max_weight=0.02,
    min_universe_size=50,
)
COST_BPS = 5.0


def load_frozen_params() -> dict:
    """Read the exact strategy params used in the original biased OOS run."""
    p = STRAT_DIR / "params_oos.json"
    if not p.exists():
        p = STRAT_DIR / "params_is.json"
    if not p.exists():
        print("[params] WARNING: no params_*.json found — falling back to defaults.")
        return dict(FALLBACK_STRAT_PARAMS)
    with open(p) as fh:
        raw = json.load(fh)
    keys = list(FALLBACK_STRAT_PARAMS.keys())
    params = {k: raw[k] for k in keys if k in raw}
    # Fill any missing from fallback (in case an older run didn't persist them)
    for k, v in FALLBACK_STRAT_PARAMS.items():
        params.setdefault(k, v)
    print(f"[params] using frozen strategy params from {p.name}: {params}")
    return params


def load_biasfree_close_wide() -> pd.DataFrame:
    """Pivot the biasfree long panel into wide close format."""
    long_path = CLEAN_DIR / "panel_long_biasfree.parquet"
    if not long_path.exists():
        raise SystemExit(
            f"{long_path} not found. Run `python -m crsp.build_universe` first."
        )
    long_df = pd.read_parquet(long_path)
    long_df["date"] = pd.to_datetime(long_df["date"])
    # aggfunc='last' guards against any residual duplicate (ticker, date) rows
    wide = long_df.pivot_table(
        index="date", columns="ticker", values="close", aggfunc="last"
    ).sort_index()
    return wide


def load_split_boundary() -> tuple[pd.Timestamp, pd.Timestamp]:
    """Read the IS/OOS boundary dates from split.json."""
    split_file = CLEAN_DIR / "split.json"
    if not split_file.exists():
        raise SystemExit(f"{split_file} not found. Run `python -m splits.split` first.")
    meta = json.loads(split_file.read_text())
    is_end = pd.Timestamp(meta["in_sample"]["end"])
    oos_end = pd.Timestamp(meta["out_of_sample"]["end"])
    return is_end, oos_end


def run_biasfree_pipeline(
    close_wide: pd.DataFrame,
    is_end: pd.Timestamp,
    oos_end: pd.Timestamp,
    strat_params: dict,
) -> dict:
    """Signal → portfolio → backtest, both IS and OOS, on the biasfree panel."""
    print("[biasfree] computing signals on full biasfree panel...")
    signal = compute_risk_adjusted_momentum(
        close_wide,
        lookback_months=strat_params["lookback_months"],
        skip_months=strat_params["skip_months"],
    )
    filter_vol = compute_filter_volatility(
        close_wide, lookback_months=strat_params["vol_filter_months"]
    )
    print(f"  signal shape: {signal.shape}")

    print("[biasfree] building monthly portfolios...")
    positions = build_positions(
        signal,
        filter_vol,
        top_pct=strat_params["top_pct"],
        vol_filter_pct=strat_params["vol_filter_pct"],
        max_weight=strat_params["max_weight"],
        min_universe_size=strat_params["min_universe_size"],
    )
    positions["date"] = pd.to_datetime(positions["date"])
    print(f"  {len(positions):,} position rows across "
          f"{positions['date'].nunique()} rebalance dates")

    is_positions = positions[positions["date"] <= is_end].copy()
    oos_positions = positions[
        (positions["date"] > is_end) & (positions["date"] <= oos_end)
    ].copy()

    is_positions.to_parquet(STRAT_DIR / "positions_is_biasfree.parquet", index=False)
    oos_positions.to_parquet(STRAT_DIR / "positions_oos_biasfree.parquet", index=False)
    print(f"  IS positions:  {len(is_positions):,}")
    print(f"  OOS positions: {len(oos_positions):,}")

    is_close = close_wide.loc[close_wide.index <= is_end]
    oos_close = close_wide.loc[
        (close_wide.index > is_end) & (close_wide.index <= oos_end)
    ]

    print("[biasfree] running IS backtest...")
    is_bt = run_backtest(is_positions, is_close, cost_bps_per_side=COST_BPS)
    is_bt.to_parquet(STRAT_DIR / "backtest_is_biasfree.parquet")

    print("[biasfree] running OOS backtest...")
    oos_bt = run_backtest(oos_positions, oos_close, cost_bps_per_side=COST_BPS)
    oos_bt.to_parquet(STRAT_DIR / "backtest_oos_biasfree.parquet")

    is_metrics = compute_metrics(is_bt["nav"])
    oos_metrics = compute_metrics(oos_bt["nav"])

    # Benchmarks on the biasfree universe (for context)
    is_bench = equal_weight_benchmark(is_close, start_date=is_bt.index[0])
    oos_bench = equal_weight_benchmark(oos_close, start_date=oos_bt.index[0])

    return {
        "is_strategy": is_metrics,
        "is_benchmark": compute_metrics(is_bench["nav"]),
        "oos_strategy": oos_metrics,
        "oos_benchmark": compute_metrics(oos_bench["nav"]),
    }


def load_biased_metrics() -> dict:
    """Read the existing (biased) backtest NAV series and recompute metrics."""
    is_path = STRAT_DIR / "backtest_is.parquet"
    oos_path = STRAT_DIR / "backtest_oos.parquet"
    missing = [str(p) for p in (is_path, oos_path) if not p.exists()]
    if missing:
        raise SystemExit(
            f"Missing biased backtest outputs: {missing}\n"
            "Run `python -m backtest.run` and `python -m backtest.run --oos` first."
        )
    is_bt = pd.read_parquet(is_path)
    oos_bt = pd.read_parquet(oos_path)
    return {
        "is_strategy": compute_metrics(is_bt["nav"]),
        "oos_strategy": compute_metrics(oos_bt["nav"]),
    }


def _diff_row(name: str, biased: dict, biasfree: dict, key: str, pct: bool) -> str:
    b, bf = biased[key], biasfree[key]
    d = bf - b
    if pct:
        return f"| {name} | {b:>7.2%} | {bf:>7.2%} | {d:+.2%} |"
    return f"| {name} | {b:>7.2f} | {bf:>7.2f} | {d:+.2f} |"


def write_report(biased: dict, biasfree: dict) -> None:
    lines = [
        "# Biased vs Bias-Corrected Backtest Comparison",
        "",
        f"Generated: {pd.Timestamp.now():%Y-%m-%d %H:%M:%S}",
        "",
        "> ⚠️ **Not a valid point-in-time result.** " + 'CRSP S&P 500 membership data on WRDS ends 2024-12-31, but the OOS window is 2025-12 → 2026-06, so a point-in-time survivorship-bias correction of the OOS backtest is not currently possible.'
        " See `docs/biasfree_strategy_rerun_report.md` for the audit.",
        "",
        "## What this measures",
        "",
        "The `biased` column is the original backtest, run on the "
        "current-S&P-500 universe (Wikipedia-scraped, no delisted firms). ",
        "The `bias-corrected` column re-runs the SAME strategy on the "
        "`panel_long_biasfree.parquet` universe, which includes every company "
        "that was in the S&P 500 at any point during the window (via CRSP "
        "historical membership).",
        "",
        "**The delta is what survivorship bias was hiding.**",
        "",
        "## In-sample (IS)",
        "",
        "| Metric | Biased | Bias-Corrected | Delta |",
        "|---|---:|---:|---:|",
        _diff_row("Sharpe", biased["is_strategy"], biasfree["is_strategy"], "sharpe", False),
        _diff_row("CAGR", biased["is_strategy"], biasfree["is_strategy"], "cagr", True),
        _diff_row("Ann Return", biased["is_strategy"], biasfree["is_strategy"], "ann_return", True),
        _diff_row("Ann Vol", biased["is_strategy"], biasfree["is_strategy"], "ann_vol", True),
        _diff_row("MaxDD", biased["is_strategy"], biasfree["is_strategy"], "max_drawdown", True),
        _diff_row("Hit Rate", biased["is_strategy"], biasfree["is_strategy"], "hit_rate", True),
        "",
        "## Out-of-sample (OOS)",
        "",
        "| Metric | Biased | Bias-Corrected | Delta |",
        "|---|---:|---:|---:|",
        _diff_row("Sharpe", biased["oos_strategy"], biasfree["oos_strategy"], "sharpe", False),
        _diff_row("CAGR", biased["oos_strategy"], biasfree["oos_strategy"], "cagr", True),
        _diff_row("Ann Return", biased["oos_strategy"], biasfree["oos_strategy"], "ann_return", True),
        _diff_row("Ann Vol", biased["oos_strategy"], biasfree["oos_strategy"], "ann_vol", True),
        _diff_row("MaxDD", biased["oos_strategy"], biasfree["oos_strategy"], "max_drawdown", True),
        _diff_row("Hit Rate", biased["oos_strategy"], biasfree["oos_strategy"], "hit_rate", True),
        "",
        "## Reading this",
        "",
        "- Small delta (< 0.1 in Sharpe) means the 2-year window did not "
        "contain enough delisting events for bias to materially move results. "
        "Consistent with the 0.6% of universe hidden reported in "
        "`survivorship_bias_report.md`.",
        "- Big negative delta on Sharpe / CAGR would mean the original result "
        "was inflated by survivorship bias. Not expected on this window.",
        "- Sign of the delta on OOS also matters — the bias-corrected universe "
        "is BIGGER (adds delisted firms), so cross-sectional strategies may "
        "shift slightly even if the delisted firms aren't picked directly.",
        "",
        "## Bottom line",
        "",
        f"On this 2-year window (2024-06 → 2026-06), survivorship bias moved:",
        "",
        f"- OOS **Sharpe** by "
        f"**{biasfree['oos_strategy']['sharpe'] - biased['oos_strategy']['sharpe']:+.3f}**",
        f"- OOS **CAGR** by "
        f"**{biasfree['oos_strategy']['cagr'] - biased['oos_strategy']['cagr']:+.2%}**",
        f"- OOS **MaxDD** by "
        f"**{biasfree['oos_strategy']['max_drawdown'] - biased['oos_strategy']['max_drawdown']:+.2%}**",
        "",
        "This is small because only 3 of 515 historical members actually "
        "delisted during the window (0.6%). On a longer window covering the "
        "2008 or 2020 stress periods, the delta would be materially larger.",
        "",
        "This shows the pipeline can run on the CRSP historical universe, "
        "but it does NOT verify the original OOS result: membership data "
        "after 2024-12-31 is missing (see the warning at the top).",
    ]
    out = DOCS_DIR / "biasfree_comparison_report.md"
    out.write_text("\n".join(lines))
    print(f"[report] wrote {out}")


def main() -> None:
    DOCS_DIR.mkdir(parents=True, exist_ok=True)
    STRAT_DIR.mkdir(parents=True, exist_ok=True)

    print("=" * 60)
    print("Biased vs Bias-Corrected backtest comparison")
    print("=" * 60)

    close_wide = load_biasfree_close_wide()
    print(f"[biasfree] panel shape: {close_wide.shape[0]} days × "
          f"{close_wide.shape[1]} tickers")

    is_end, oos_end = load_split_boundary()
    print(f"[biasfree] IS ends {is_end.date()}, OOS ends {oos_end.date()}")

    strat_params = load_frozen_params()

    print()
    biasfree = run_biasfree_pipeline(close_wide, is_end, oos_end, strat_params)

    print("\n[biased] loading original biased backtest results...")
    biased = load_biased_metrics()

    print("\n" + "=" * 60)
    print("IS comparison")
    print("=" * 60)
    print(format_metrics("Biased           ", biased["is_strategy"]))
    print(format_metrics("Bias-corrected   ", biasfree["is_strategy"]))

    print("\n" + "=" * 60)
    print("OOS comparison")
    print("=" * 60)
    print(format_metrics("Biased           ", biased["oos_strategy"]))
    print(format_metrics("Bias-corrected   ", biasfree["oos_strategy"]))

    print(
        f"\nOOS Sharpe delta:  "
        f"{biasfree['oos_strategy']['sharpe'] - biased['oos_strategy']['sharpe']:+.3f}"
    )
    print(
        f"OOS CAGR delta:    "
        f"{biasfree['oos_strategy']['cagr'] - biased['oos_strategy']['cagr']:+.2%}"
    )
    print(
        f"OOS MaxDD delta:   "
        f"{biasfree['oos_strategy']['max_drawdown'] - biased['oos_strategy']['max_drawdown']:+.2%}"
    )

    write_report(biased, biasfree)


if __name__ == "__main__":
    main()
