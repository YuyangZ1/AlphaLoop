"""
Aggregate Alpaca hourly bars into per-session daily summaries and compute
derived signals that only extended-hours data can produce:

  - overnight_gap  : (regular_open - previous_regular_close) / prev_reg_close
                     (how much price moved while the market was closed —
                     captures overnight earnings, macro news, foreign moves)
  - post_move      : (post_close - reg_close) / reg_close
                     (post-market drift, often flags an earnings release
                     that happened after the bell)
  - pre_volume_frac: pre-market volume / (pre + regular volume for the day)

Prerequisites
-------------
    python -m alpaca_data.fetch_extended    # writes data/alpaca/extended_hours_bars.parquet

Output
------
data/alpaca/session_daily.parquet
    long-format daily-session table (ticker × date × session)
data/alpaca/derived_signals.parquet
    wide-format one row per (ticker, date) with overnight_gap, post_move,
    pre_volume_frac, plus reg_return for correlation studies.
docs/extended_hours_report.md
    Human-readable summary.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
ALPACA_DIR = ROOT / "data" / "alpaca"
DOCS_DIR = ROOT / "docs"


def _load_bars() -> pd.DataFrame:
    p = ALPACA_DIR / "extended_hours_bars.parquet"
    if not p.exists():
        raise SystemExit(
            f"{p} not found. Run `python -m alpaca_data.fetch_extended` first."
        )
    df = pd.read_parquet(p)
    df["timestamp"] = pd.to_datetime(df["timestamp"], utc=True)
    df["et_date"] = pd.to_datetime(df["et_date"])
    return df


def _aggregate_by_session(bars: pd.DataFrame) -> pd.DataFrame:
    """Collapse hourly bars into one row per (ticker, et_date, session)."""
    bars = bars.sort_values(["ticker", "timestamp"])
    grp = bars.groupby(["ticker", "et_date", "session"])
    agg = grp.agg(
        open=("open", "first"),
        high=("high", "max"),
        low=("low", "min"),
        close=("close", "last"),
        volume=("volume", "sum"),
        n_bars=("close", "count"),
    ).reset_index()
    return agg


def _pivot_for_signals(session_daily: pd.DataFrame) -> pd.DataFrame:
    """
    Pivot to a wide table where each (ticker, date) has columns for the
    three sessions' close prices and volumes. Then compute derived signals.
    """
    piv = (
        session_daily
        .pivot_table(
            index=["ticker", "et_date"],
            columns="session",
            values=["open", "close", "volume"],
            aggfunc="first",
        )
    )
    # Flatten multi-index columns
    piv.columns = [f"{sess}_{fld}" for fld, sess in piv.columns]
    piv = piv.reset_index().sort_values(["ticker", "et_date"])

    # Regular return same-day
    if "reg_open" in piv.columns and "reg_close" in piv.columns:
        piv["reg_return"] = piv["reg_close"] / piv["reg_open"] - 1.0

    # Overnight gap needs previous regular close within the same ticker
    piv["prev_reg_close"] = piv.groupby("ticker")["reg_close"].shift(1)
    piv["overnight_gap"] = piv["reg_open"] / piv["prev_reg_close"] - 1.0

    # Post-market move relative to regular close
    if "post_close" in piv.columns:
        piv["post_move"] = piv["post_close"] / piv["reg_close"] - 1.0

    # Volume fraction: pre-market share of pre+reg
    if "pre_volume" in piv.columns and "reg_volume" in piv.columns:
        denom = piv["pre_volume"].fillna(0) + piv["reg_volume"].fillna(0)
        piv["pre_volume_frac"] = piv["pre_volume"].fillna(0) / denom.replace(0, np.nan)

    return piv


def _summarize(bars: pd.DataFrame, sig: pd.DataFrame) -> dict:
    n_bars = len(bars)
    session_counts = bars["session"].value_counts().to_dict()
    n_tickers = int(bars["ticker"].nunique())
    n_dates = int(bars["et_date"].nunique())

    # Aggregate volume by session
    vol_by_session = (
        bars.groupby("session")["volume"].sum()
        if "volume" in bars.columns else pd.Series(dtype=float)
    )
    total_vol = float(vol_by_session.sum()) or 1.0
    vol_pct = (vol_by_session / total_vol * 100).to_dict()

    # Signal-level stats
    def _safe_mean(s):
        return float(s.dropna().mean()) if s.notna().any() else float("nan")

    def _safe_std(s):
        return float(s.dropna().std()) if s.notna().sum() > 1 else float("nan")

    signals_stats = {}
    for col in ("overnight_gap", "post_move", "pre_volume_frac", "reg_return"):
        if col in sig.columns:
            signals_stats[col] = {
                "n_valid": int(sig[col].notna().sum()),
                "mean": _safe_mean(sig[col]),
                "std": _safe_std(sig[col]),
            }

    # Correlation: does overnight_gap predict same-day reg_return?
    if {"overnight_gap", "reg_return"}.issubset(sig.columns):
        pair = sig[["overnight_gap", "reg_return"]].dropna()
        corr_gap_regret = float(pair["overnight_gap"].corr(pair["reg_return"])) if len(pair) > 2 else float("nan")
    else:
        corr_gap_regret = float("nan")

    # Correlation: does post_move predict NEXT day's reg_return (per ticker)?
    if {"post_move", "reg_return"}.issubset(sig.columns):
        sig2 = sig.copy()
        sig2["next_reg_return"] = sig2.groupby("ticker")["reg_return"].shift(-1)
        pair = sig2[["post_move", "next_reg_return"]].dropna()
        corr_post_next = float(pair["post_move"].corr(pair["next_reg_return"])) if len(pair) > 2 else float("nan")
    else:
        corr_post_next = float("nan")

    return {
        "n_bars": n_bars,
        "n_tickers": n_tickers,
        "n_dates": n_dates,
        "session_counts": session_counts,
        "vol_pct_by_session": vol_pct,
        "signal_stats": signals_stats,
        "corr_gap_vs_regret": corr_gap_regret,
        "corr_post_vs_next_regret": corr_post_next,
    }


def write_report(summary: dict, sig: pd.DataFrame) -> None:
    def _fmt_pct(x):
        return "n/a" if pd.isna(x) else f"{x:.2%}"

    def _fmt_num(x, dp=3):
        return "n/a" if pd.isna(x) else f"{x:.{dp}f}"

    vol_pct = summary["vol_pct_by_session"]
    sc = summary["session_counts"]

    lines = [
        "# Alpaca Extended-Hours Report",
        "",
        f"Generated: {pd.Timestamp.now():%Y-%m-%d %H:%M:%S}",
        "Source:    Alpaca `StockHistoricalDataClient` (IEX feed, free tier)",
        "",
        "## Coverage",
        "",
        f"- Total hourly bars: **{summary['n_bars']:,}**",
        f"- Distinct tickers:  **{summary['n_tickers']}**",
        f"- Trading dates:     **{summary['n_dates']}**",
        "",
        "### Row counts by session",
        "",
        "| Session | Rows | % of total |",
        "|---|---:|---:|",
    ]
    total_rows = sum(sc.values()) or 1
    for s in ("pre", "reg", "post"):
        n = sc.get(s, 0)
        lines.append(f"| {s} | {n:,} | {n / total_rows:.1%} |")
    lines += [
        "",
        "### Share of total volume by session",
        "",
        "| Session | Volume share |",
        "|---|---:|",
    ]
    for s in ("pre", "reg", "post"):
        lines.append(f"| {s} | {vol_pct.get(s, 0):.2f}% |")
    lines += [
        "",
        "**Sanity check**: regular hours should carry the bulk of volume "
        "(typically 90-95% for S&P 500 names on IEX). Pre-market volume "
        "concentrates around 8:30-9:30 ET (macro releases); post-market "
        "concentrates around 4:00-4:30 ET (earnings prints).",
        "",
        "## Derived signals",
        "",
        "Aggregating hourly bars into daily per-session summaries, we can "
        "compute signals that daily-close data alone cannot produce.",
        "",
        "| Signal | Definition | N valid | Mean | Std |",
        "|---|---|---:|---:|---:|",
    ]
    definitions = {
        "overnight_gap": "(reg_open − previous_reg_close) / previous_reg_close",
        "post_move": "(post_close − reg_close) / reg_close",
        "pre_volume_frac": "pre_volume / (pre_volume + reg_volume)",
        "reg_return": "(reg_close − reg_open) / reg_open",
    }
    for sig_name, stats in summary["signal_stats"].items():
        lines.append(
            f"| `{sig_name}` | {definitions.get(sig_name, '')} | "
            f"{stats['n_valid']:,} | {_fmt_pct(stats['mean'])} | "
            f"{_fmt_pct(stats['std'])} |"
        )
    lines += [
        "",
        "## Cross-correlations",
        "",
        f"- **Corr(overnight_gap, same-day reg_return)** = "
        f"`{_fmt_num(summary['corr_gap_vs_regret'])}` — does the overnight "
        "gap continue into the regular session, or does it fade?",
        f"- **Corr(post_move, NEXT-day reg_return)** = "
        f"`{_fmt_num(summary['corr_post_vs_next_regret'])}` — does an "
        "after-hours move predict the next trading day?",
        "",
        "**Interpretation guide**:",
        "",
        "- Positive `Corr(overnight_gap, reg_return)` = overnight moves "
        "persist into the day (momentum extension). Negative = mean-"
        "reversion pattern where overnight enthusiasm/panic gets faded.",
        "- Positive `Corr(post_move, next_reg_return)` = post-earnings "
        "drift is present in this window (a classic anomaly). Near zero "
        "= market efficiently prices in overnight news by next open.",
        "",
        "## How this fits the wider project",
        "",
        "The extended-hours data is not currently fed back into our "
        "momentum signal — the signal is built on daily adjusted closes "
        "from Massive. Two natural extensions this file enables:",
        "",
        "1. **Overnight-gap filter**: drop names with abnormally large "
        "overnight gaps at rebalance date (they've already re-priced; the "
        "signal is stale).",
        "2. **Post-earnings-drift factor**: use `post_move` on earnings "
        "days as an additional signal alongside momentum.",
        "",
        "3. **Better fill-price assumption in backtest**: instead of "
        "market-on-close, model open-of-T+1 execution using the actual "
        "pre-market bars to see how much the current backtest overstates "
        "achievable returns.",
    ]

    out = DOCS_DIR / "extended_hours_report.md"
    out.write_text("\n".join(lines))
    print(f"[report] wrote {out}")


def main() -> None:
    DOCS_DIR.mkdir(parents=True, exist_ok=True)
    ALPACA_DIR.mkdir(parents=True, exist_ok=True)

    print("[extended] loading hourly bars...")
    bars = _load_bars()
    print(f"  {len(bars):,} bars, "
          f"{bars['ticker'].nunique()} tickers, "
          f"{bars['et_date'].nunique()} dates")

    print("[extended] aggregating into per-session daily summaries...")
    session_daily = _aggregate_by_session(bars)
    session_daily.to_parquet(ALPACA_DIR / "session_daily.parquet", index=False)
    print(f"  {len(session_daily):,} (ticker, date, session) rows")

    print("[extended] computing derived signals (overnight_gap, post_move, ...)")
    sig = _pivot_for_signals(session_daily)
    sig.to_parquet(ALPACA_DIR / "derived_signals.parquet", index=False)
    print(f"  {len(sig):,} (ticker, date) rows")

    print("\n[extended] summary stats:")
    summary = _summarize(bars, sig)
    print(f"  session row counts: {summary['session_counts']}")
    print(f"  volume % by session: "
          f"pre={summary['vol_pct_by_session'].get('pre', 0):.2f}%  "
          f"reg={summary['vol_pct_by_session'].get('reg', 0):.2f}%  "
          f"post={summary['vol_pct_by_session'].get('post', 0):.2f}%")
    for name, stats in summary["signal_stats"].items():
        mean = stats["mean"]
        print(f"  {name}: n={stats['n_valid']:,}  "
              f"mean={('n/a' if pd.isna(mean) else f'{mean:+.4%}')}")
    print(f"  Corr(overnight_gap, reg_return)         = "
          f"{summary['corr_gap_vs_regret']:+.4f}")
    print(f"  Corr(post_move, next-day reg_return)    = "
          f"{summary['corr_post_vs_next_regret']:+.4f}")

    write_report(summary, sig)


if __name__ == "__main__":
    main()
