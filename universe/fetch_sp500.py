"""
Step 0: Define the trading universe.

Pulls the current S&P 500 constituents from Wikipedia and writes them to
universe/sp500_constituents.csv. This is the baseline universe for the
whole project — every downstream step (data fetch, strategy, backtest)
reads from this file.

Note on survivorship bias: this list is the *current* S&P 500, not the
historical membership. For a rigorous baseline that's acceptable, but
flag it as a known limitation when reporting results.
"""

from __future__ import annotations

from pathlib import Path

import pandas as pd

WIKIPEDIA_URL = "https://en.wikipedia.org/wiki/List_of_S%26P_500_companies"
OUTPUT = Path(__file__).resolve().parent / "sp500_constituents.csv"


def fetch_sp500() -> pd.DataFrame:
    """Scrape the current S&P 500 constituent table from Wikipedia."""
    tables = pd.read_html(WIKIPEDIA_URL)
    df = tables[0]  # first table on the page is the constituent list

    # Normalize column names — Wikipedia sometimes tweaks them
    df.columns = [c.strip().lower().replace(" ", "_") for c in df.columns]

    # Standardize the ticker column name across schema versions
    ticker_col = next(
        (c for c in df.columns if c in {"symbol", "ticker"}), None
    )
    if ticker_col is None:
        raise RuntimeError(f"Could not find ticker column. Got: {df.columns}")
    df = df.rename(columns={ticker_col: "ticker"})

    # Massive / most APIs use dot-separated class shares (BRK.B) — Wikipedia
    # uses BRK.B already, but some sources use BRK-B. Normalize to dot form.
    df["ticker"] = df["ticker"].str.replace("-", ".", regex=False).str.strip()

    return df


def main() -> None:
    df = fetch_sp500()
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(OUTPUT, index=False)
    print(f"Wrote {len(df)} tickers to {OUTPUT}")
    print("Sample tickers:", df["ticker"].head(10).tolist())


if __name__ == "__main__":
    main()
