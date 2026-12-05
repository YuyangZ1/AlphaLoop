"""
Step 2, half 1: pull CRSP daily stock file for the same universe + window
as our Massive data.

CRSP tables used
----------------
- crsp.dsf         : daily stock file (one row per PERMNO per date)
                     fields: permno, date, prc, openprc, askhi, bidlo, vol, ret, ...
- crsp.stocknames  : ticker <-> PERMNO time-varying map
                     fields: permno, ticker, namedt, nameenddt, ...

Why we need stocknames
----------------------
Massive keys by TICKER; CRSP keys by PERMNO. Ticker symbols get reused
(BNY!). To join, we look up each Massive ticker in CRSP.stocknames within our
window, resolve the PERMNO, then pull crsp.dsf for those PERMNOs.

CRSP's `prc` field can be negative — CRSP uses a negative sign to indicate
"this is the mid of bid/ask, no trade actually happened at this price". For
comparison purposes we take the absolute value.

Output
------
data/crsp/crsp_daily.parquet
    columns: ticker, permno, date, open, high, low, close, volume, ret
    key:     (ticker, date) — matches Massive's key for easy join
"""

from __future__ import annotations

import argparse
from pathlib import Path

import pandas as pd

from crsp.connect import get_conn

ROOT = Path(__file__).resolve().parent.parent
UNIVERSE_FILE = ROOT / "universe" / "sp500_constituents.csv"
CLEAN_DIR = ROOT / "data" / "clean"
CRSP_DIR = ROOT / "data" / "crsp"


def _get_massive_window() -> tuple[str, str]:
    """Read the date range from our cleaned Massive panel."""
    panel = pd.read_parquet(CLEAN_DIR / "panel_long.parquet")
    panel["date"] = pd.to_datetime(panel["date"])
    start = panel["date"].min().date().isoformat()
    end = panel["date"].max().date().isoformat()
    return start, end


def _resolve_permnos(conn, tickers: list[str], start: str, end: str) -> pd.DataFrame:
    """
    Return a (ticker, permno, namedt, nameenddt) table from crsp.stocknames
    for the given tickers whose name range overlaps [start, end].
    """
    # CRSP tickers are uppercase, no dot for class shares (BRK.B → BRK)
    # We keep the dot form from Wikipedia for readability; CRSP uses no dot.
    # We'll try both forms.
    tickers_no_dot = [t.replace(".", "") for t in tickers]

    ticker_list_sql = "', '".join(sorted(set(tickers + tickers_no_dot)))
    query = f"""
        SELECT permno, ticker, namedt, nameenddt, comnam, shrcd, exchcd
        FROM crsp.stocknames
        WHERE ticker IN ('{ticker_list_sql}')
          AND nameenddt >= '{start}'
          AND namedt   <= '{end}'
    """
    print(f"[crsp] resolving PERMNOs for {len(tickers)} tickers...")
    df = conn.raw_sql(query, date_cols=["namedt", "nameenddt"])
    print(f"[crsp]   found {df['permno'].nunique()} distinct PERMNOs "
          f"across {len(df)} name records")
    return df


def _fetch_dsf(conn, permnos: list[int], start: str, end: str) -> pd.DataFrame:
    """Pull crsp.dsf for the given PERMNOs and window."""
    permno_list = ", ".join(str(p) for p in sorted(set(permnos)))
    query = f"""
        SELECT permno, date, prc, openprc, askhi, bidlo, vol, ret, cfacpr, cfacshr
        FROM crsp.dsf
        WHERE permno IN ({permno_list})
          AND date BETWEEN '{start}' AND '{end}'
    """
    print(f"[crsp] pulling daily bars for {len(set(permnos))} PERMNOs "
          f"from {start} to {end}...")
    df = conn.raw_sql(query, date_cols=["date"])
    print(f"[crsp]   pulled {len(df):,} rows")
    return df


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--tickers",
        nargs="+",
        default=None,
        help="optional subset (default: all tickers from universe CSV)",
    )
    args = parser.parse_args()

    CRSP_DIR.mkdir(parents=True, exist_ok=True)

    # 1. Get the Massive window + ticker universe
    start, end = _get_massive_window()
    print(f"[crsp] Massive window: {start} → {end}")

    if args.tickers:
        tickers = args.tickers
    else:
        tickers = pd.read_csv(UNIVERSE_FILE)["ticker"].tolist()
    print(f"[crsp] universe size: {len(tickers)}")

    # 2. Connect
    conn = get_conn()

    # 3. Resolve tickers → PERMNOs via crsp.stocknames
    names = _resolve_permnos(conn, tickers, start, end)
    if names.empty:
        raise SystemExit("No PERMNOs matched. Check the ticker list.")

    # 4. Pull daily bars
    dsf = _fetch_dsf(conn, names["permno"].unique().tolist(), start, end)

    # 5. Join back to ticker via name-range overlap
    # For each (permno, date), find the ticker that was valid on that date.
    dsf = dsf.merge(
        names[["permno", "ticker", "namedt", "nameenddt"]],
        on="permno",
        how="left",
    )
    dsf = dsf[
        (dsf["date"] >= dsf["namedt"]) & (dsf["date"] <= dsf["nameenddt"])
    ].copy()

    # 6. Clean up CRSP quirks
    # 6a. prc can be negative to signal "bid/ask midpoint, no trade" — take abs.
    # 6b. Apply split adjustment so we compare like-for-like with Massive
    #     (which returns adjusted=true).
    #        adjusted_price = raw_price / cfacpr
    #        adjusted_volume = raw_volume * cfacshr
    #     Guard against NaN / zero factors (rare, but breaks division).
    safe_cfacpr = dsf["cfacpr"].where(dsf["cfacpr"].abs() > 1e-9, other=1.0)
    safe_cfacshr = dsf["cfacshr"].fillna(1.0)

    dsf["close"] = dsf["prc"].abs() / safe_cfacpr
    dsf["open"] = dsf["openprc"].abs() / safe_cfacpr
    dsf["high"] = dsf["askhi"].abs() / safe_cfacpr
    dsf["low"] = dsf["bidlo"].abs() / safe_cfacpr
    dsf["volume"] = dsf["vol"] * safe_cfacshr

    # 6c. Dedupe multi-PERMNO tickers (e.g. TAP has two share classes both
    #     showing up as "TAP"). Pick the row with the highest volume per
    #     (ticker, date) — that's the primary listing.
    before = len(dsf)
    dsf = (
        dsf.sort_values(["ticker", "date", "volume"], ascending=[True, True, False])
        .drop_duplicates(subset=["ticker", "date"], keep="first")
    )
    dropped = before - len(dsf)
    if dropped:
        print(f"[crsp]   deduped {dropped:,} secondary-class rows on (ticker,date)")

    # 7. Emit
    out_cols = ["ticker", "permno", "date", "open", "high", "low", "close",
                "volume", "ret", "cfacpr", "cfacshr"]
    dsf = dsf[out_cols].sort_values(["ticker", "date"])
    out_path = CRSP_DIR / "crsp_daily.parquet"
    dsf.to_parquet(out_path, index=False)
    print(
        f"[crsp] wrote {out_path}  "
        f"({len(dsf):,} rows, {dsf['ticker'].nunique()} tickers)"
    )

    conn.close()


if __name__ == "__main__":
    main()
