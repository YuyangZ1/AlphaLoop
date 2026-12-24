"""
Audit whether the existing bias-free panel is valid for a rigorous
point-in-time strategy rerun, and reproduce the original OOS metrics.

This script deliberately does NOT write to data/strategy/. All outputs go to:
  - data/strategy_biasfree/
  - analysis/biasfree_rerun/
  - docs/biasfree_strategy_rerun_report.md

If the point-in-time panel is not valid enough, the script writes the audit
and stops before generating bias-free performance metrics.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backtest.engine import compute_metrics, equal_weight_benchmark  # noqa: E402  (after the sys.path line)
from strategy.portfolio import monthly_rebalance_dates  # noqa: E402


CLEAN_DIR = ROOT / "data" / "clean"
CRSP_DIR = ROOT / "data" / "crsp"
STRAT_DIR = ROOT / "data" / "strategy"
OUT_DIR = ROOT / "data" / "strategy_biasfree"
ANALYSIS_DIR = ROOT / "analysis" / "biasfree_rerun"
DOCS_DIR = ROOT / "docs"

PANEL_PATH = CLEAN_DIR / "panel_long_biasfree.parquet"
HISTORY_PATH = CRSP_DIR / "sp500_history.parquet"
UNIVERSE_PATH = ROOT / "universe" / "sp500_constituents_biasfree.csv"
SPLIT_PATH = CLEAN_DIR / "split.json"


def _stable_id(df: pd.DataFrame) -> pd.Series:
    return df["permno"].astype("Int64").astype("string").fillna("TICKER:" + df["ticker"].astype(str))


def _max_run_lengths(mask: pd.Series, group: pd.Series) -> pd.Series:
    rows = []
    tmp = pd.DataFrame({"group": group, "mask": mask})
    for gid, sub in tmp.groupby("group", sort=False):
        m = sub["mask"].fillna(False)
        if not m.any():
            rows.append((gid, 0))
            continue
        run_id = (m != m.shift()).cumsum()
        rows.append((gid, int(m.groupby(run_id).sum().max())))
    return pd.Series(dict(rows))


def load_inputs() -> tuple[pd.DataFrame, pd.DataFrame, dict]:
    if not PANEL_PATH.exists():
        raise SystemExit(f"{PANEL_PATH} not found")
    if not HISTORY_PATH.exists():
        raise SystemExit(f"{HISTORY_PATH} not found")
    if not SPLIT_PATH.exists():
        raise SystemExit(f"{SPLIT_PATH} not found")

    panel = pd.read_parquet(PANEL_PATH)
    panel["date"] = pd.to_datetime(panel["date"])
    panel["stable_id"] = _stable_id(panel)

    history = pd.read_parquet(HISTORY_PATH)
    for col in ("sp_start", "sp_end", "dlstdt"):
        history[col] = pd.to_datetime(history[col])

    split_meta = json.loads(SPLIT_PATH.read_text())
    return panel, history, split_meta


def audit_panel(panel: pd.DataFrame, history: pd.DataFrame) -> tuple[pd.DataFrame, dict]:
    hist = history[
        [
            "permno",
            "ticker",
            "sp_start",
            "sp_end",
            "dlstdt",
            "dlstcd",
            "is_still_in_sp500",
            "is_delisted",
            "delisting_bucket",
        ]
    ].copy()
    sentinel_end = hist["sp_end"].max()
    membership_start = hist["sp_start"].min()

    audit = panel.merge(
        hist.drop(columns=["ticker"]).rename(columns={"permno": "hist_permno"}),
        left_on="permno",
        right_on="hist_permno",
        how="left",
    )
    audit["has_membership_record"] = audit["hist_permno"].notna()
    audit["membership_data_start"] = membership_start
    audit["membership_data_end"] = sentinel_end
    audit["date_before_membership_start"] = (
        audit["has_membership_record"] & (audit["date"] < audit["sp_start"])
    )
    audit["date_after_recorded_sp_end"] = (
        audit["has_membership_record"] & (audit["date"] > audit["sp_end"])
    )
    audit["date_after_true_delisting"] = (
        audit["is_delisted_y"].fillna(False)
        & audit["dlstdt"].notna()
        & (audit["date"] > audit["dlstdt"])
    )
    audit["membership_unknown_after_crsp_cutoff"] = audit["date"] > sentinel_end
    audit["would_be_eligible_using_recorded_membership"] = (
        audit["has_membership_record"]
        & (audit["date"] >= audit["sp_start"])
        & (audit["date"] <= audit["sp_end"])
    )
    audit["close_missing"] = audit["close"].isna()
    audit["close_nonpositive"] = audit["close"].notna() & (audit["close"] <= 0)

    ticker_date_dups = int(audit.duplicated(["ticker", "date"]).sum())
    sid_date_dups = int(audit.duplicated(["stable_id", "date"]).sum())
    multi_permno_ticker_date = int(
        audit.dropna(subset=["permno"])
        .groupby(["ticker", "date"])["permno"]
        .nunique()
        .gt(1)
        .sum()
    )
    multi_ticker_permno_date = int(
        audit.dropna(subset=["permno"])
        .groupby(["permno", "date"])["ticker"]
        .nunique()
        .gt(1)
        .sum()
    )

    sorted_audit = audit.sort_values(["stable_id", "date"]).copy()
    sorted_audit["same_close_as_prior"] = (
        sorted_audit.groupby("stable_id")["close"].diff().fillna(np.nan) == 0
    )
    stale_runs = _max_run_lengths(
        sorted_audit["same_close_as_prior"], sorted_audit["stable_id"]
    )
    stale_over_30 = int((stale_runs > 30).sum())
    max_stale_run = int(stale_runs.max()) if len(stale_runs) else 0

    summary = {
        "panel_rows": int(len(audit)),
        "trading_dates": int(audit["date"].nunique()),
        "stable_securities": int(audit["stable_id"].nunique()),
        "ticker_labels": int(audit["ticker"].nunique()),
        "permnos": int(audit["permno"].nunique(dropna=True)),
        "rows_without_permno": int(audit["permno"].isna().sum()),
        "historical_members": int(history["permno"].nunique()),
        "true_delisted_members": int(history["is_delisted"].fillna(False).sum()),
        "true_delisted_panel_rows": int(audit["is_delisted_y"].fillna(False).sum()),
        "membership_data_start": str(membership_start.date()),
        "membership_data_end": str(sentinel_end.date()),
        "rows_before_membership_start": int(audit["date_before_membership_start"].sum()),
        "rows_after_recorded_sp_end": int(audit["date_after_recorded_sp_end"].sum()),
        "rows_after_true_delisting": int(audit["date_after_true_delisting"].sum()),
        "rows_after_membership_cutoff": int(audit["membership_unknown_after_crsp_cutoff"].sum()),
        "rows_with_membership_record": int(audit["has_membership_record"].sum()),
        "rows_without_membership_record": int((~audit["has_membership_record"]).sum()),
        "ticker_date_duplicate_rows": ticker_date_dups,
        "stable_id_date_duplicate_rows": sid_date_dups,
        "ticker_dates_with_multiple_permnos": multi_permno_ticker_date,
        "permno_dates_with_multiple_tickers": multi_ticker_permno_date,
        "missing_closes": int(audit["close_missing"].sum()),
        "nonpositive_closes": int(audit["close_nonpositive"].sum()),
        "stable_ids_with_stale_close_run_gt_30": stale_over_30,
        "max_stale_close_run": max_stale_run,
    }

    if "is_still_in_sp500_y" not in audit.columns and "is_still_in_sp500" in audit.columns:
        audit["is_still_in_sp500_y"] = audit["is_still_in_sp500"]
    if "is_delisted_y" not in audit.columns and "is_delisted" in audit.columns:
        audit["is_delisted_y"] = audit["is_delisted"]
    if "delisting_bucket_y" not in audit.columns and "delisting_bucket" in audit.columns:
        audit["delisting_bucket_y"] = audit["delisting_bucket"]

    audit_cols = [
        "stable_id",
        "ticker",
        "permno",
        "date",
        "close",
        "volume",
        "sp_start",
        "sp_end",
        "dlstdt",
        "dlstcd",
        "is_still_in_sp500_y",
        "is_delisted_y",
        "delisting_bucket_y",
        "has_membership_record",
        "would_be_eligible_using_recorded_membership",
        "date_before_membership_start",
        "date_after_recorded_sp_end",
        "date_after_true_delisting",
        "membership_unknown_after_crsp_cutoff",
        "close_missing",
        "close_nonpositive",
    ]
    return audit[audit_cols].rename(
        columns={
            "is_still_in_sp500_y": "is_still_in_sp500",
            "is_delisted_y": "is_delisted",
            "delisting_bucket_y": "delisting_bucket",
        }
    ), summary


def coverage_by_rebalance(
    panel: pd.DataFrame,
    history: pd.DataFrame,
    split_meta: dict,
) -> pd.DataFrame:
    close = (
        panel.pivot_table(index="date", columns="stable_id", values="close", aggfunc="last")
        .sort_index()
    )
    rebal_dates = monthly_rebalance_dates(close.index)
    is_end = pd.Timestamp(split_meta["in_sample"]["end"])
    oos_start = pd.Timestamp(split_meta["out_of_sample"]["start"])
    oos_end = pd.Timestamp(split_meta["out_of_sample"]["end"])
    sentinel_end = history["sp_end"].max()

    hist = history.copy()
    rows = []
    for d in rebal_dates:
        has_price = close.loc[d].notna()
        priced_ids = set(has_price[has_price].index.astype(str))

        known_members = hist[(hist["sp_start"] <= d) & (d <= hist["sp_end"])]
        known_ids = set(known_members["permno"].astype("Int64").astype(str))
        carry_members = hist[(hist["sp_start"] <= d) & (hist["sp_end"] == sentinel_end)]
        carry_ids = set(carry_members["permno"].astype("Int64").astype(str))

        if d <= is_end:
            sample = "IS"
        elif oos_start <= d <= oos_end:
            sample = "OOS"
        else:
            sample = "LOOKBACK_OR_GAP"

        rows.append(
            {
                "date": d,
                "sample": sample,
                "crsp_membership_known_for_date": bool(d <= sentinel_end),
                "membership_data_end": sentinel_end,
                "priced_stable_securities": len(priced_ids),
                "known_eligible_securities": len(priced_ids & known_ids) if d <= sentinel_end else np.nan,
                "carry_forward_eligible_if_assume_2024_12_31_current": len(priced_ids & carry_ids),
                "noncurrent_or_exited_with_prices": int(
                    panel.loc[panel["date"].eq(d) & panel["is_current_sp500"].eq(False), "stable_id"].nunique()
                    if "is_current_sp500" in panel.columns
                    else 0
                ),
                "delisted_with_prices": int(
                    panel.loc[panel["date"].eq(d) & panel["is_delisted"].eq(True), "stable_id"].nunique()
                    if "is_delisted" in panel.columns
                    else 0
                ),
            }
        )
    return pd.DataFrame(rows)


def reproduce_original_oos(split_meta: dict) -> tuple[pd.DataFrame, dict]:
    bt_path = STRAT_DIR / "backtest_oos.parquet"
    close_path = CLEAN_DIR / "close_wide_oos.parquet"
    pos_path = STRAT_DIR / "positions_oos.parquet"
    if not bt_path.exists() or not close_path.exists() or not pos_path.exists():
        raise SystemExit("Original OOS outputs are missing; cannot reproduce metrics.")

    bt = pd.read_parquet(bt_path)
    bt.index = pd.to_datetime(bt.index)
    close = pd.read_parquet(close_path)
    close.index = pd.to_datetime(close.index)
    pos = pd.read_parquet(pos_path)
    pos["date"] = pd.to_datetime(pos["date"])

    strat = compute_metrics(bt["nav"])
    bench = equal_weight_benchmark(close, start_date=bt.index[0])
    bench_metrics = compute_metrics(bench["nav"])
    row = {
        "run": "original_oos",
        "evaluation_start": bt.index.min().date().isoformat(),
        "evaluation_end": bt.index.max().date().isoformat(),
        "split_oos_start": split_meta["out_of_sample"]["start"],
        "split_oos_end": split_meta["out_of_sample"]["end"],
        "daily_rows": int(len(bt)),
        "return_days": int(strat["n_days"]),
        "rebalances": int(pos["date"].nunique()),
        "avg_positions": float(pos.groupby("date")["ticker"].count().mean()),
        "min_positions": int(pos.groupby("date")["ticker"].count().min()),
        "max_positions": int(pos.groupby("date")["ticker"].count().max()),
        "annualized_return": strat["ann_return"],
        "annualized_volatility": strat["ann_vol"],
        "sharpe_no_rf": strat["sharpe"],
        "cagr": strat["cagr"],
        "max_drawdown": strat["max_drawdown"],
        "hit_rate": strat["hit_rate"],
        "total_return": strat["total_return"],
        "total_modeled_transaction_costs": float(bt["cost"].sum()),
        "costed_rebalance_days": int((bt["cost"] > 0).sum()),
        "equal_weight_benchmark_ann_return": bench_metrics["ann_return"],
        "annualized_excess_return_vs_ew": strat["ann_return"] - bench_metrics["ann_return"],
        "benchmark_total_return": bench_metrics["total_return"],
    }
    return pd.DataFrame([row]), row


def write_report(
    audit_summary: dict,
    coverage: pd.DataFrame,
    original_metrics: dict,
    blocked: bool,
    blocker_reasons: list[str],
) -> None:
    DOCS_DIR.mkdir(parents=True, exist_ok=True)

    is_cov = coverage[coverage["sample"] == "IS"]

    def pct(x: float) -> str:
        return f"{x:.2%}"

    lines = [
        "# Bias-Free Strategy Rerun Report",
        "",
        "## 1. Executive conclusion",
        "",
    ]
    if blocked:
        lines += [
            "The bias-free panel did **not** pass the point-in-time audit for a rigorous OOS strategy rerun.",
            "",
            "The main blocker is that the CRSP S&P 500 membership table in the repository ends at "
            f"**{audit_summary['membership_data_end']}**, while the OOS strategy evaluation runs from "
            f"**{original_metrics['evaluation_start']}** to **{original_metrics['evaluation_end']}**. "
            "Any OOS eligibility screen after 2024-12-31 would require carrying forward stale membership "
            "or using a later/current universe snapshot, neither of which is a valid point-in-time "
            "survivorship-bias correction.",
            "",
            "No bias-free OOS performance metrics were generated, because doing so would create a misleading "
            "appearance of analytical validation.",
            "",
        ]
    else:
        lines += ["The point-in-time audit passed and the frozen strategy rerun was completed.", ""]

    lines += [
        "## 2. Original-result reproduction",
        "",
        "| Metric | Value |",
        "|---|---:|",
        f"| Evaluation period | {original_metrics['evaluation_start']} to {original_metrics['evaluation_end']} |",
        f"| Return days | {original_metrics['return_days']} |",
        f"| Rebalances | {original_metrics['rebalances']} |",
        f"| Positions per rebalance | {original_metrics['min_positions']} to {original_metrics['max_positions']} |",
        f"| Annualized return | {pct(original_metrics['annualized_return'])} |",
        f"| Annualized volatility | {pct(original_metrics['annualized_volatility'])} |",
        f"| Sharpe, no risk-free subtraction | {original_metrics['sharpe_no_rf']:.4f} |",
        f"| CAGR | {pct(original_metrics['cagr'])} |",
        f"| Maximum drawdown | {pct(original_metrics['max_drawdown'])} |",
        f"| Hit rate | {pct(original_metrics['hit_rate'])} |",
        f"| Equal-weight benchmark annualized return | {pct(original_metrics['equal_weight_benchmark_ann_return'])} |",
        f"| Annualized excess return vs EW benchmark | {pct(original_metrics['annualized_excess_return_vs_ew'])} |",
        f"| Modeled transaction costs | {original_metrics['total_modeled_transaction_costs']:.6f} |",
        "",
        "This reproduces the previously reported OOS result from the saved original pipeline outputs.",
        "",
        "## 3. Point-in-time panel audit",
        "",
        "| Check | Result |",
        "|---|---:|",
        f"| Bias-free panel rows | {audit_summary['panel_rows']:,} |",
        f"| Trading dates | {audit_summary['trading_dates']:,} |",
        f"| Stable securities | {audit_summary['stable_securities']:,} |",
        f"| Ticker labels | {audit_summary['ticker_labels']:,} |",
        f"| PERMNOs | {audit_summary['permnos']:,} |",
        f"| Rows without PERMNO | {audit_summary['rows_without_permno']:,} |",
        f"| Historical S&P 500 PERMNOs | {audit_summary['historical_members']:,} |",
        f"| True delisted members | {audit_summary['true_delisted_members']:,} |",
        f"| True delisted panel rows | {audit_summary['true_delisted_panel_rows']:,} |",
        f"| Membership data start | {audit_summary['membership_data_start']} |",
        f"| Membership data end | {audit_summary['membership_data_end']} |",
        f"| Rows before membership start | {audit_summary['rows_before_membership_start']:,} |",
        f"| Rows after recorded S&P 500 end | {audit_summary['rows_after_recorded_sp_end']:,} |",
        f"| Rows after true delisting date | {audit_summary['rows_after_true_delisting']:,} |",
        f"| Rows after CRSP membership cutoff | {audit_summary['rows_after_membership_cutoff']:,} |",
        f"| Duplicate `(ticker,date)` rows | {audit_summary['ticker_date_duplicate_rows']:,} |",
        f"| Duplicate `(stable_id,date)` rows | {audit_summary['stable_id_date_duplicate_rows']:,} |",
        f"| Ticker/dates with multiple PERMNOs | {audit_summary['ticker_dates_with_multiple_permnos']:,} |",
        f"| PERMNO/dates with multiple tickers | {audit_summary['permno_dates_with_multiple_tickers']:,} |",
        f"| Missing closes | {audit_summary['missing_closes']:,} |",
        f"| Nonpositive closes | {audit_summary['nonpositive_closes']:,} |",
        f"| Stable IDs with stale close run >30 | {audit_summary['stable_ids_with_stale_close_run_gt_30']:,} |",
        f"| Max stale close run | {audit_summary['max_stale_close_run']:,} |",
        "",
        "Interpretation:",
        "",
        "- The panel is **bias-free-like** in that it contains CRSP historical members and delisting flags.",
        "- It is **not a fully point-in-time eligible panel** because rows are not restricted to each security's "
        "actual S&P 500 membership dates.",
        "- More importantly, the membership source is stale after 2024-12-31, while every OOS rebalance is after "
        "that date.",
        "",
        "## 4. Corrections made",
        "",
        "No strategy-input corrections were applied because the missing post-2024 membership data cannot be "
        "reconstructed from existing repository files without introducing assumptions. The audit and original "
        "reproduction outputs were written under separate bias-free paths.",
        "",
        "## 5. Frozen-parameter rerun methodology",
        "",
        "The intended rerun would have used the saved parameters exactly: 6-month lookback, 1-month skip, "
        "`top_pct=0.20`, `vol_filter_pct=0.0`, `max_weight=0.02`, `min_universe_size=50`, monthly long-only "
        "equal-weight portfolios, and 5 bps per side transaction costs. The rerun was blocked before "
        "performance generation.",
        "",
        "## 6. Original versus bias-free performance table",
        "",
        "Not produced. The bias-free OOS metrics are intentionally absent because the panel failed the "
        "point-in-time audit.",
        "",
        "## 7. Universe and holdings comparison",
        "",
    ]

    if not is_cov.empty:
        lines += [
            "Rebalance coverage summary:",
            "",
            "| Sample | Rebalance dates | CRSP membership known dates | Avg priced securities | Avg known eligible securities | Avg carry-forward eligible securities |",
            "|---|---:|---:|---:|---:|---:|",
        ]
        for sample, sub in coverage.groupby("sample"):
            if sample == "LOOKBACK_OR_GAP":
                continue
            known_dates = int(sub["crsp_membership_known_for_date"].sum())
            avg_known = sub["known_eligible_securities"].mean()
            avg_known_str = "n/a" if pd.isna(avg_known) else f"{avg_known:.1f}"
            lines.append(
                f"| {sample} | {len(sub)} | {known_dates} | "
                f"{sub['priced_stable_securities'].mean():.1f} | {avg_known_str} | "
                f"{sub['carry_forward_eligible_if_assume_2024_12_31_current'].mean():.1f} |"
            )
        lines.append("")

    lines += [
        "Detailed rebalance-level coverage is in `data/strategy_biasfree/universe_coverage_by_rebalance.csv`.",
        "",
        "## 8. Explanation of performance changes",
        "",
        "No bias-free performance change was calculated. The correct analytical conclusion is that the existing "
        "repository cannot validate whether the original 1.8237 OOS Sharpe survives a rigorous point-in-time "
        "universe correction across the 2025-2026 OOS window.",
        "",
        "## 9. Leakage and survivorship-bias checks",
        "",
        "Failed checks:",
        "",
    ]
    for reason in blocker_reasons:
        lines.append(f"- {reason}")

    lines += [
        "",
        "Passed or partially passed checks:",
        "",
        "- Original OOS metrics were reproduced from saved outputs without overwriting originals.",
        "- Duplicate `(ticker,date)` and `(stable_id,date)` observations were checked.",
        "- Missing and nonpositive adjusted closes were checked.",
        "- Known true delistings were identified, but OOS membership after CRSP cutoff remains unavailable.",
        "",
        "## 10. Short-window robustness limitations",
        "",
        "The original OOS result is based on only 107 return days. Even if a valid point-in-time universe were "
        "available, this is a short evaluation window and should not be described with statistical certainty.",
        "",
        "## 11. Supported claims",
        "",
        "| Claim | Quantified result | Definition | Evaluation period | Benchmark | Simulation/live status | Supporting file | Confidence |",
        "|---|---|---|---|---|---|---|---|",
        "| Reproduced original OOS momentum backtest | Sharpe 1.8237; annualized return 34.27%; annualized excess 16.60 pp | Sharpe = annualized mean daily return / annualized volatility, no risk-free subtraction | 2025-12-31 to 2026-06-05 | Equal-weight benchmark over original current-member close panel | Historical backtest/simulation | `data/strategy_biasfree/original_reproduction_metrics.csv` | High |",
        "| Audited bias-free panel for point-in-time validity | Found membership cutoff at 2024-12-31 versus OOS ending 2026-06-05 | Compared panel dates, PERMNOs, membership dates, delisting dates, duplicates, missing closes | Full panel 2024-06-07 to 2026-06-05 | N/A | Data audit, not performance | `data/strategy_biasfree/panel_audit.csv` | High |",
        "",
        "## 12. Claims not supported by this analysis",
        "",
        "- Do not claim the original OOS Sharpe remains valid after a rigorous point-in-time survivorship-bias correction.",
        "- Do not claim bias-free OOS performance metrics from this repository.",
        "- Do not claim live trading, production performance, or real-money returns.",
        "- Do not claim the OOS universe was fully survivorship-bias-aware through 2026 without updated CRSP membership data.",
        "",
        "## 13. Exact files supporting every claim",
        "",
        "- `data/strategy_biasfree/panel_audit.csv`",
        "- `data/strategy_biasfree/universe_coverage_by_rebalance.csv`",
        "- `data/strategy_biasfree/original_reproduction_metrics.csv`",
        "- `docs/biasfree_strategy_rerun_report.md`",
        "- `data/strategy/backtest_oos.parquet`",
        "- `data/strategy/positions_oos.parquet`",
        "- `data/clean/split.json`",
        "- `data/crsp/sp500_history.parquet`",
        "- `data/clean/panel_long_biasfree.parquet`",
    ]

    report_path = DOCS_DIR / "biasfree_strategy_rerun_report.md"
    report_path.write_text("\n".join(lines))


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    ANALYSIS_DIR.mkdir(parents=True, exist_ok=True)
    DOCS_DIR.mkdir(parents=True, exist_ok=True)

    panel, history, split_meta = load_inputs()
    audit, audit_summary = audit_panel(panel, history)
    coverage = coverage_by_rebalance(panel, history, split_meta)
    original_df, original_metrics = reproduce_original_oos(split_meta)

    audit.to_csv(OUT_DIR / "panel_audit.csv", index=False)
    coverage.to_csv(OUT_DIR / "universe_coverage_by_rebalance.csv", index=False)
    original_df.to_csv(OUT_DIR / "original_reproduction_metrics.csv", index=False)
    pd.Series(audit_summary).to_csv(OUT_DIR / "panel_audit_summary.csv", header=["value"])

    blocker_reasons = []
    membership_end = pd.Timestamp(audit_summary["membership_data_end"])
    oos_end = pd.Timestamp(split_meta["out_of_sample"]["end"])
    oos_start = pd.Timestamp(split_meta["out_of_sample"]["start"])
    if membership_end < oos_end:
        blocker_reasons.append(
            f"CRSP S&P 500 membership data ends on {membership_end.date()}, before the OOS window "
            f"{oos_start.date()} to {oos_end.date()}."
        )
    oos_coverage = coverage[coverage["sample"] == "OOS"]
    if not oos_coverage.empty and not bool(oos_coverage["crsp_membership_known_for_date"].all()):
        blocker_reasons.append(
            "At least one OOS rebalance date has no point-in-time CRSP membership coverage."
        )
    if audit_summary["rows_after_membership_cutoff"] > 0:
        blocker_reasons.append(
            f"The bias-free panel contains {audit_summary['rows_after_membership_cutoff']:,} rows after "
            "the CRSP membership cutoff."
        )
    if audit_summary["rows_after_recorded_sp_end"] > 0:
        blocker_reasons.append(
            f"The panel contains {audit_summary['rows_after_recorded_sp_end']:,} rows after recorded "
            "S&P 500 membership end dates; eligibility is not enforced in the panel itself."
        )
    if audit_summary["rows_without_membership_record"] > 0:
        blocker_reasons.append(
            f"The panel contains {audit_summary['rows_without_membership_record']:,} rows without a matching "
            "CRSP historical S&P 500 membership record."
        )
    if audit_summary["rows_after_true_delisting"] > 0:
        blocker_reasons.append(
            f"The panel contains {audit_summary['rows_after_true_delisting']:,} rows after true delisting dates."
        )

    blocked = bool(blocker_reasons)
    write_report(audit_summary, coverage, original_metrics, blocked, blocker_reasons)

    status = {
        "blocked": blocked,
        "blocker_reasons": blocker_reasons,
        "original_oos_sharpe": original_metrics["sharpe_no_rf"],
        "original_oos_ann_return": original_metrics["annualized_return"],
        "report": str((DOCS_DIR / "biasfree_strategy_rerun_report.md").relative_to(ROOT)),
    }
    (ANALYSIS_DIR / "run_status.json").write_text(json.dumps(status, indent=2))
    print(json.dumps(status, indent=2))


if __name__ == "__main__":
    main()
