"""
Pull hourly bars from Alpaca (IEX feed, free tier) over the project window
for every ticker that ever appeared in an IS or OOS position. IEX bars
include extended-hours activity (pre-market 4:00-9:30 ET and post-market
16:00-20:00 ET), which is what makes this file valuable — none of our
other sources (Massive, CRSP daily) has extended hours.

Sessions
--------
Each bar is classified by its START-of-bar hour in America/New_York:

    hour ∈ [4, 8]   → "pre"    (pre-market)
    hour ∈ [9, 15]  → "reg"    (regular session; the 9:00 bar covers
                                the 30 min pre-market + 30 min regular,
                                but the vast majority of the volume
                                lands post-9:30, so we treat it as reg)
    hour ∈ [16, 19] → "post"   (after-hours)
    anything else   → "closed" (should be zero rows)

Rate-limit strategy
-------------------
Alpaca free tier is 200 req/min. `StockBarsRequest` supports multi-symbol
requests, so we send ONE request per calendar month covering ALL tickers.
For a 2-year window that's ~24 requests — well under the limit.

Reuses `paper_trading.client.get_data_client()` so we don't duplicate the
.env / API-key loading logic.

Output
------
data/alpaca/extended_hours_bars.parquet
    columns: ticker, timestamp (UTC), et_date, et_hour, session,
             open, high, low, close, volume, trade_count, vwap
    key:     (ticker, timestamp)
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import pandas as pd

from paper_trading.client import get_data_client
from ratelimit import RateLimiter

ROOT = Path(__file__).resolve().parent.parent
STRAT_DIR = ROOT / "data" / "strategy"
CLEAN_DIR = ROOT / "data" / "clean"
ALPACA_DIR = ROOT / "data" / "alpaca"

# Chunk size — 1 calendar month per request. Small enough to stay under
# Alpaca's per-request row cap, large enough to keep total request count low.
CHUNK_DAYS = 30


def _classify_session(et_hour: int) -> str:
    if 4 <= et_hour <= 8:
        return "pre"
    if 9 <= et_hour <= 15:
        return "reg"
    if 16 <= et_hour <= 19:
        return "post"
    return "closed"


def _get_tickers() -> list[str]:
    """Union of IS + OOS tickers — the stocks the strategy ever cared about."""
    tickers: set[str] = set()
    for kind in ("is", "oos"):
        p = STRAT_DIR / f"positions_{kind}.parquet"
        if p.exists():
            tickers.update(pd.read_parquet(p)["ticker"].unique())
    if not tickers:
        raise SystemExit(
            "No positions found. Run `python -m strategy.run` (+ `--oos`) first."
        )
    return sorted(tickers)


def _get_window() -> tuple[datetime, datetime]:
    p = CLEAN_DIR / "panel_long.parquet"
    if not p.exists():
        raise SystemExit(f"{p} not found. Run `python -m cleaning.clean` first.")
    df = pd.read_parquet(p)
    df["date"] = pd.to_datetime(df["date"])
    start = df["date"].min().to_pydatetime().replace(tzinfo=timezone.utc)
    end = df["date"].max().to_pydatetime().replace(tzinfo=timezone.utc)
    return start, end


def _fetch_chunk(client, tickers, start_dt, end_dt):
    """One Alpaca request for all tickers over [start_dt, end_dt)."""
    from alpaca.data.requests import StockBarsRequest
    from alpaca.data.timeframe import TimeFrame

    req = StockBarsRequest(
        symbol_or_symbols=tickers,
        timeframe=TimeFrame.Hour,
        start=start_dt,
        end=end_dt,
    )
    resp = client.get_stock_bars(req)
    # BarSet exposes .df — a MultiIndex (symbol, timestamp) DataFrame
    if not hasattr(resp, "df") or resp.df is None or resp.df.empty:
        return pd.DataFrame()
    return resp.df.copy()


def main() -> None:
    ALPACA_DIR.mkdir(parents=True, exist_ok=True)

    tickers = _get_tickers()
    start, end = _get_window()
    print(f"[extended] window:  {start.date()} → {end.date()}")
    print(f"[extended] tickers: {len(tickers)}")

    client = get_data_client()

    # Share a 200 req/min budget across any concurrent ingestion workers
    # (Redis-backed; falls back to an in-process bucket if Redis is down).
    limiter = RateLimiter(max_per_min=200, key="ratelimit:alpaca")

    print(f"[extended] fetching hourly bars in {CHUNK_DAYS}-day chunks...")
    frames = []
    current = start
    chunk_i = 0
    while current < end:
        chunk_end = min(current + timedelta(days=CHUNK_DAYS), end)
        chunk_i += 1
        limiter.acquire()  # block until a request token is available
        df = _fetch_chunk(client, tickers, current, chunk_end)
        n = len(df)
        print(f"  chunk {chunk_i:>2} {current.date()} → {chunk_end.date()}: "
              f"{n:>7,} rows")
        if not df.empty:
            frames.append(df)
        current = chunk_end

    if not frames:
        raise SystemExit("no bars returned from Alpaca — check keys / feed / window")

    bars = pd.concat(frames)
    bars = bars.reset_index()
    print(f"\n[extended] total rows: {len(bars):,}")

    # Standardize + enrich
    bars["timestamp"] = pd.to_datetime(bars["timestamp"], utc=True)
    et_time = bars["timestamp"].dt.tz_convert("America/New_York")
    bars["et_date"] = et_time.dt.date
    bars["et_hour"] = et_time.dt.hour
    bars["session"] = bars["et_hour"].apply(_classify_session)
    bars = bars.rename(columns={"symbol": "ticker"})

    out_cols = [
        "ticker", "timestamp", "et_date", "et_hour", "session",
        "open", "high", "low", "close", "volume", "trade_count", "vwap",
    ]
    bars = bars[[c for c in out_cols if c in bars.columns]]

    out = ALPACA_DIR / "extended_hours_bars.parquet"
    bars.to_parquet(out, index=False)
    print(f"[extended] wrote {out}")

    print("\n=== Session breakdown (row counts) ===")
    print(bars["session"].value_counts().to_string())
    print(f"\n=== Coverage ===")
    print(f"  distinct tickers with bars: {bars['ticker'].nunique()}")
    print(f"  distinct trading dates:     {bars['et_date'].nunique()}")


if __name__ == "__main__":
    main()
