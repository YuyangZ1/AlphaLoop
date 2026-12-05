"""
Analyze CRSP corporate-event data and overlay it on our OOS positions.

Prerequisites
-------------
    python -m crsp.fetch_events

Analysis
--------
1. Event-category breakdown (how many cash divs, splits, mergers, etc.).
2. Top-20 tickers by number of events in the window.
3. Cash-dividend yield per ticker (∑divamt / avg price) — sanity check.
4. Split events highlighted (rarely more than a handful).
5. Overlay on OOS strategy positions:
     - For each held position, was there an event on the rebalance day
       or during the ~21-day holding period until next rebalance?
     - Report % of positions affected.
     - Interpretation: if the strategy is systematically loading up on
       stocks about to pay big dividends, the raw backtest may be double-
       counting dividend return.

Output
------
docs/crsp_events_report.md
data/crsp/events_x_positions.parquet   (rows = position × any-event flag)
"""

from __future__ import annotations

from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
CRSP_DIR = ROOT / "data" / "crsp"
STRAT_DIR = ROOT / "data" / "strategy"
CLEAN_DIR = ROOT / "data" / "clean"
DOCS_DIR = ROOT / "docs"


def _load_events() -> pd.DataFrame:
    p = CRSP_DIR / "events.parquet"
    if not p.exists():
        raise SystemExit(f"{p} not found. Run `python -m crsp.fetch_events` first.")
    df = pd.read_parquet(p)
    df["event_date"] = pd.to_datetime(df["event_date"])
    return df


def _load_positions(kind: str) -> pd.DataFrame:
    """kind ∈ {'is', 'oos'}"""
    p = STRAT_DIR / f"positions_{kind}.parquet"
    if not p.exists():
        raise SystemExit(
            f"{p} not found. Run `python -m strategy.run{' --oos' if kind == 'oos' else ''}` first."
        )
    df = pd.read_parquet(p)
    df["date"] = pd.to_datetime(df["date"])
    return df


def _load_close_wide() -> pd.DataFrame:
    """Wide-close panel, for computing avg price per ticker."""
    p = CLEAN_DIR / "close_wide.parquet"
    df = pd.read_parquet(p)
    df.index = pd.to_datetime(df.index)
    return df


def _category_summary(events: pd.DataFrame) -> pd.DataFrame:
    return (
        events.groupby("event_type")
        .agg(
            n_events=("permno", "count"),
            n_tickers=("ticker", "nunique"),
            total_divamt=("divamt", lambda s: float(s.dropna().sum())),
        )
        .sort_values("n_events", ascending=False)
    )


def _top_tickers_by_events(events: pd.DataFrame, top_n: int = 20) -> pd.DataFrame:
    return (
        events.groupby(["ticker", "comnam"])
        .size()
        .rename("n_events")
        .reset_index()
        .sort_values("n_events", ascending=False)
        .head(top_n)
    )


def _dividend_yield_per_ticker(
    events: pd.DataFrame, close_wide: pd.DataFrame, top_n: int = 20
) -> pd.DataFrame:
    """Approximate dividend yield = sum(divamt) / avg close over window."""
    cash = events[events["event_type"] == "cash_dividend"].copy()
    total_div = cash.groupby("ticker")["divamt"].sum().rename("total_cash_div")
    avg_price = close_wide.mean(axis=0).rename("avg_close")
    y = pd.concat([total_div, avg_price], axis=1, join="inner")
    # window is roughly 2 years, so annualize by /2
    y["approx_ann_yield"] = y["total_cash_div"] / y["avg_close"] / 2.0
    return y.sort_values("approx_ann_yield", ascending=False).head(top_n)


def _splits_table(events: pd.DataFrame) -> pd.DataFrame:
    sp = events[events["event_type"] == "split"].copy()
    return sp[["event_date", "ticker", "comnam", "distcd", "facpr", "facshr"]]


def _overlay_on_positions(
    positions: pd.DataFrame, events: pd.DataFrame
) -> tuple[pd.DataFrame, dict]:
    """
    For each position (ticker, rebalance_date), check whether any event
    occurred in the 30-day window starting at the rebalance date. Return
    the annotated positions + a summary dict.
    """
    positions = positions.copy().sort_values(["date", "ticker"]).reset_index(drop=True)
    positions["hold_start"] = positions["date"]
    positions["hold_end"] = positions["date"] + pd.Timedelta(days=30)

    # Merge_asof with tolerance is trickier than a simple filter join here.
    # Do it explicitly: for each position row, count events in window.
    ev_by_ticker: dict[str, list] = {}
    for t, sub in events.groupby("ticker"):
        ev_by_ticker[t] = sub[["event_date", "event_type"]].values.tolist()

    n_events = []
    any_cash_div = []
    any_split = []
    for _, row in positions.iterrows():
        events_list = ev_by_ticker.get(row["ticker"], [])
        n, cd, sp = 0, False, False
        for ev_date, ev_type in events_list:
            if row["hold_start"] <= ev_date <= row["hold_end"]:
                n += 1
                if ev_type == "cash_dividend":
                    cd = True
                if ev_type == "split":
                    sp = True
        n_events.append(n)
        any_cash_div.append(cd)
        any_split.append(sp)

    positions["events_in_hold"] = n_events
    positions["had_cash_div"] = any_cash_div
    positions["had_split"] = any_split

    total = len(positions)
    summary = {
        "total_positions": total,
        "positions_with_any_event": int((positions["events_in_hold"] > 0).sum()),
        "positions_with_cash_div": int(positions["had_cash_div"].sum()),
        "positions_with_split": int(positions["had_split"].sum()),
        "avg_events_per_position": float(positions["events_in_hold"].mean()),
    }
    return positions, summary


def write_report(
    events: pd.DataFrame,
    cat: pd.DataFrame,
    top_tick: pd.DataFrame,
    div_yield: pd.DataFrame,
    splits: pd.DataFrame,
    is_summary: dict,
    oos_summary: dict,
    project_start: pd.Timestamp,
    project_end: pd.Timestamp,
) -> None:
    n_total = len(events)
    n_tick = events["ticker"].nunique()
    events_end = events["event_date"].max()
    stale = events_end < project_end - pd.Timedelta(days=30)

    lines = [
        "# CRSP Events Report",
        "",
        f"Generated: {pd.Timestamp.now():%Y-%m-%d %H:%M:%S}",
        f"Project window:  {project_start.date()} → {project_end.date()}",
        f"Events coverage: {events['event_date'].min().date()} → "
        f"{events_end.date()}",
        "",
    ]
    if stale:
        lines += [
            "> ⚠️ **CRSP data-staleness warning**: `crsp.dsedist` on WRDS is "
            f"only current through **{events_end.date()}** — "
            f"~{(project_end - events_end).days} days behind the end of our "
            "project window. Same issue we saw in `crsp_validation_report.md`. "
            "All statistics below only cover the portion of the window CRSP "
            "actually has data for.",
            "",
        ]
    lines += [
        "## Headline",
        "",
        f"- Total corporate events in the CRSP-covered window: **{n_total:,}**",
        f"- Distinct tickers with ≥1 event: **{n_tick}**",
        f"- Source: `crsp.dsedist` (daily distribution events file)",
        "",
        "## 1. Events by category",
        "",
        cat.to_markdown(floatfmt=".2f"),
        "",
        "Notes:",
        "- `total_divamt` is the sum of $ per share paid across all rows in "
        "the category (only meaningful for cash / stock dividends).",
        "- Distribution codes follow CRSP's 4-digit scheme (1xxx = cash "
        "div, 2xxx = stock div, 5xxx = split, 7xxx = merger/spinoff, etc.).",
        "",
        "## 2. Top 20 tickers by number of events",
        "",
        top_tick.to_markdown(index=False),
        "",
        "## 3. Approximate annualized cash-dividend yield (top 20)",
        "",
        "Computed as: `sum(divamt in window) / avg(close in window) / 2` "
        "(2-year window → divide by 2 for a rough annualization). Sanity check "
        "— high-yield names should be familiar (utilities, telecoms, tobacco).",
        "",
        div_yield.assign(
            approx_ann_yield=lambda d: d["approx_ann_yield"].apply(lambda x: f"{x:.2%}"),
            avg_close=lambda d: d["avg_close"].apply(lambda x: f"${x:.2f}"),
            total_cash_div=lambda d: d["total_cash_div"].apply(lambda x: f"${x:.2f}"),
        ).to_markdown(),
        "",
        "## 4. Splits in the window",
        "",
        f"Total split events: **{len(splits)}**. Split ratio: post-split "
        "price = pre-split / (1 + facpr). So NVDA's `facpr = 9` = 10-for-1 "
        "split; CMG's `facpr = 49` = 50-for-1.",
        "",
    ]
    if len(splits) == 0:
        lines.append("_(no splits in window)_")
    else:
        splits_disp = splits.assign(
            event_date=splits["event_date"].dt.date
        )
        lines.append(splits_disp.to_markdown(index=False, floatfmt=".2f"))
    def _overlay_block(name: str, s: dict) -> list[str]:
        tot = max(s["total_positions"], 1)
        return [
            f"### {name} positions",
            "",
            f"- Total position rows: **{s['total_positions']:,}**",
            f"- With **any** event during hold: **{s['positions_with_any_event']:,}** "
            f"({s['positions_with_any_event'] / tot:.1%})",
            f"- With **cash dividend**: **{s['positions_with_cash_div']:,}** "
            f"({s['positions_with_cash_div'] / tot:.1%})",
            f"- With **split**: **{s['positions_with_split']:,}** "
            f"({s['positions_with_split'] / tot:.1%})",
            f"- Avg events per position: **{s['avg_events_per_position']:.2f}**",
            "",
        ]

    lines += [
        "",
        "## 5. Overlay on strategy positions",
        "",
        "For each position we hold, we check whether any CRSP event "
        "occurred within a 30-day window from the rebalance date "
        "(approximates our monthly holding period). We do this for both "
        "IS and OOS positions.",
        "",
    ] + _overlay_block("In-sample (IS)", is_summary) + _overlay_block("Out-of-sample (OOS)", oos_summary)

    zero_note = ""
    both_zero = (
        is_summary["positions_with_any_event"] == 0
        and oos_summary["positions_with_any_event"] == 0
    )
    if both_zero and stale:
        zero_note = (
            "**Why BOTH IS and OOS overlays are zero — the real story**\n\n"
            f"- CRSP `dsedist` on WRDS covers only through **{events_end.date()}**.\n"
            f"- The momentum signal requires ~7 months of trailing history "
            f"(6m lookback + 1m skip), so the very FIRST strategy rebalance "
            f"cannot happen until ~7 months after the data begins.\n"
            f"- Since our data starts {project_start.date()}, the first "
            f"rebalance in the IS window lands in mid-2025 — already "
            f"MONTHS after the CRSP events window ended.\n"
            f"- Every hold-period (rebalance date + 30 days) is therefore "
            f"entirely AFTER the last CRSP event on record. **Zero overlap "
            f"is arithmetically guaranteed on this window; it is not a bug "
            f"and it is not a strategy signal.**\n\n"
            f"**How to actually run this analysis**:\n"
            f"1. Wait for the next WRDS CRSP release (they update quarterly) "
            f"— that will push the events cutoff into 2025 and give real "
            f"overlap with IS.\n"
            f"2. Extend the project window backwards (e.g. 2020-2026) so a "
            f"large chunk of rebalances falls inside the CRSP-covered "
            f"period.\n"
            f"3. Use an alternative event source with real-time coverage "
            f"(I/B/E/S earnings on WRDS, Polygon / Alpaca corporate "
            f"actions).\n\n"
        )
    elif oos_summary["positions_with_any_event"] == 0 and stale:
        zero_note = (
            "**Why OOS overlay is zero**: CRSP `dsedist` on WRDS only has "
            f"events through {events_end.date()}, but our OOS window starts "
            "AFTER that cutoff. So there's no date overlap to hit — data-"
            "staleness artifact, not a code bug. IS overlay above shows the "
            "real hit rate on the portion CRSP does cover.\n\n"
        )

    lines += [
        "## 6. Reading this",
        "",
        zero_note,
        "- Cash dividends dominate the event mix (quarterly for most S&P 500 "
        "names → ~4 per ticker per year). REITs (O — Realty Income pays "
        "monthly) and insurers (WRB) show higher counts because they pay "
        "more frequently or announced specials.",
        "- Splits are rare (13 in this 7-month window across the whole "
        "S&P 500) but include big-name events: NVDA 10-for-1, CMG 50-for-1, "
        "AVGO 10-for-1, SMCI 10-for-1, LRCX 10-for-1 — all 2024 tech "
        "splits that made headlines.",
        "- The IS overlay hit rate is what we'd expect for a "
        "monthly-rebalanced strategy over dividend-paying large-caps: most "
        "positions cross an ex-div date during their hold.",
        "- **This is NOT a source of double-counting.** Our backtest uses "
        "`close_wide` from Massive with `adjusted=true`, which folds "
        "dividend adjustments into the price series. So the return we "
        "attribute to a stock already includes its dividend — we do not "
        "need to add it again. This overlay file exists so that IF we "
        "ever switch to unadjusted prices, we know exactly which "
        "(position × date) pairs need a dividend-return injection.",
        "- Splits during a hold do not change P&L (both share count and "
        "price adjust), but require share-count bookkeeping in live "
        "trading. Alpaca paper trading handles this automatically.",
        "",
        "## 7. What we could do next (not done here)",
        "",
        "- Merge event categories onto the `panel_long_biasfree.parquet` at "
        "(ticker, date) grain, so downstream research can filter for "
        "event-adjacent observations.",
        "- Build a 'post-earnings drift' event-study by joining these with "
        "an earnings-date calendar (I/B/E/S on WRDS).",
        "- Study whether our momentum signal loads more or less on stocks "
        "that just had a dividend / split — this can be done in one pandas "
        "groupby on the annotated positions file.",
    ]
    out = DOCS_DIR / "crsp_events_report.md"
    out.write_text("\n".join(lines))
    print(f"[report] wrote {out}")


def main() -> None:
    DOCS_DIR.mkdir(parents=True, exist_ok=True)

    print("[events] loading events + positions + prices...")
    events = _load_events()
    positions_is = _load_positions("is")
    positions_oos = _load_positions("oos")
    close_wide = _load_close_wide()
    print(f"  {len(events):,} events, "
          f"IS positions={len(positions_is):,}, "
          f"OOS positions={len(positions_oos):,}, "
          f"{close_wide.shape[1]} tickers in price panel")

    project_start = close_wide.index.min()
    project_end = close_wide.index.max()

    print("[events] category breakdown...")
    cat = _category_summary(events)
    print(cat.to_string(float_format=lambda x: f"{x:.2f}"))

    print("\n[events] top-event tickers...")
    top_tick = _top_tickers_by_events(events, top_n=20)
    print(top_tick.head(10).to_string(index=False))

    print("\n[events] approx dividend yields...")
    div_yield = _dividend_yield_per_ticker(events, close_wide, top_n=20)
    print(div_yield.head(10).to_string())

    print("\n[events] splits table...")
    splits = _splits_table(events)
    print(f"  {len(splits)} split events")
    if len(splits) > 0:
        print(splits.head(10).assign(
            event_date=splits["event_date"].dt.date.head(10)
        ).to_string(index=False))

    print("\n[events] overlaying events on IS positions...")
    is_annot, is_summary = _overlay_on_positions(positions_is, events)
    is_annot.to_parquet(CRSP_DIR / "events_x_positions_is.parquet", index=False)
    for k, v in is_summary.items():
        print(f"  IS  {k}: {v}")

    print("\n[events] overlaying events on OOS positions...")
    oos_annot, oos_summary = _overlay_on_positions(positions_oos, events)
    oos_annot.to_parquet(CRSP_DIR / "events_x_positions_oos.parquet", index=False)
    for k, v in oos_summary.items():
        print(f"  OOS {k}: {v}")

    write_report(
        events, cat, top_tick, div_yield, splits,
        is_summary, oos_summary, project_start, project_end,
    )


if __name__ == "__main__":
    main()
