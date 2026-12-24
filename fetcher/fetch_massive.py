"""
Step 1: Pull historical daily OHLCV from Massive (massive.com).

Reads tickers from universe/sp500_constituents.csv and writes each ticker's
adjusted-for-splits daily bars to data/raw/{ticker}.parquet over the
requested look-back window (default: 5 years).

Massive's REST API is modeled after the Polygon-style aggregates endpoint:
    GET /v2/aggs/ticker/{ticker}/range/1/day/{from}/{to}

Authentication is via the `apiKey` query parameter, read from MASSIVE_API_KEY
in .env. The free tier ("Stocks Basic") gives 2 years of end-of-day history;
to backfill the full 5 years you need at least the Starter plan.

Usage:
    python -m fetcher.fetch_massive                 # 5 years, default
    python -m fetcher.fetch_massive --years 3       # last 3 years
    python -m fetcher.fetch_massive --tickers AAPL MSFT   # subset for testing
"""

from __future__ import annotations

import argparse
import os
import time
from datetime import date, timedelta
from pathlib import Path

import pandas as pd
import requests
from dotenv import load_dotenv
from tqdm import tqdm

ROOT = Path(__file__).resolve().parent.parent
UNIVERSE_FILE = ROOT / "universe" / "sp500_constituents.csv"
OUT_DIR = ROOT / "data" / "raw"
BASE_URL = "https://api.massive.com"  # confirm against your account dashboard


def _load_api_key() -> str:
    load_dotenv(ROOT / ".env")
    key = os.getenv("MASSIVE_API_KEY")
    if not key:
        raise RuntimeError(
            "MASSIVE_API_KEY not found. Copy .env.example to .env and fill it in."
        )
    return key


def _fetch_one(
    ticker: str,
    start: str,
    end: str,
    api_key: str,
    session: requests.Session,
    max_retries: int = 3,
) -> pd.DataFrame:
    """Pull adjusted daily bars for one ticker. Returns an empty DataFrame on failure."""
    # Massive's ticker-range aggregates endpoint mirrors Polygon's contract.
    url = (
        f"{BASE_URL}/v2/aggs/ticker/{ticker}/range/1/day/{start}/{end}"
    )
    params: dict[str, str | int] = {"adjusted": "true", "sort": "asc", "limit": 50000, "apiKey": api_key}

    for attempt in range(max_retries):
        try:
            r = session.get(url, params=params, timeout=30)
            if r.status_code == 429:
                # Free tier is rate-limited; back off and retry.
                time.sleep(15 * (attempt + 1))
                continue
            r.raise_for_status()
            payload = r.json()
        except requests.RequestException as e:
            if attempt == max_retries - 1:
                print(f"  [warn] {ticker}: giving up after {max_retries} retries — {e}")
                return pd.DataFrame()
            time.sleep(2 ** attempt)
            continue

        results = payload.get("results") or []
        if not results:
            return pd.DataFrame()

        df = pd.DataFrame(results)
        # Massive/Polygon field names: t=ms timestamp, o/h/l/c=price, v=volume, vw=VWAP
        df = df.rename(
            columns={
                "t": "timestamp_ms",
                "o": "open",
                "h": "high",
                "l": "low",
                "c": "close",
                "v": "volume",
                "vw": "vwap",
                "n": "n_trades",
            }
        )
        df["date"] = pd.to_datetime(df["timestamp_ms"], unit="ms").dt.date
        df["ticker"] = ticker
        cols = ["ticker", "date", "open", "high", "low", "close", "volume", "vwap"]
        return df[[c for c in cols if c in df.columns]]

    return pd.DataFrame()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--years", type=int, default=5, help="look-back in years")
    parser.add_argument(
        "--tickers",
        nargs="+",
        default=None,
        help="optional subset (default: full S&P 500)",
    )
    parser.add_argument(
        "--sleep",
        type=float,
        default=0.2,
        help="sleep between requests in seconds (free tier rate limits)",
    )
    args = parser.parse_args()

    api_key = _load_api_key()
    OUT_DIR.mkdir(parents=True, exist_ok=True)

    end_date = date.today()
    start_date = end_date - timedelta(days=int(365.25 * args.years))
    start, end = start_date.isoformat(), end_date.isoformat()
    print(f"Fetching {start} → {end}")

    if args.tickers:
        tickers = args.tickers
    else:
        tickers = pd.read_csv(UNIVERSE_FILE)["ticker"].tolist()
    print(f"Universe size: {len(tickers)}")

    session = requests.Session()
    ok, skipped = 0, 0
    for ticker in tqdm(tickers, desc="fetching"):
        # Massive uses `.` for class shares (BRK.B) which the path will url-encode.
        df = _fetch_one(ticker, start, end, api_key, session)
        if df.empty:
            skipped += 1
            continue
        df.to_parquet(OUT_DIR / f"{ticker}.parquet", index=False)
        ok += 1
        time.sleep(args.sleep)

    print(f"\nDone. {ok} tickers written, {skipped} skipped → {OUT_DIR}")


if __name__ == "__main__":
    main()
