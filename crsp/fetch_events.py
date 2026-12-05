"""
Pull CRSP daily distribution events (crsp.dsedist) for every S&P 500
historical member over our project window.

What's in crsp.dsedist
----------------------
One row per corporate action. Key fields:

    permno   : CRSP security identifier
    dclrdt   : declaration date (announcement)
    exdt     : ex-distribution date (price adjusts on this day) — MOST
               USEFUL for us, since this is when a rebalance would notice
    rcrddt   : record date (must own by this date)
    paydt    : payment date (cash arrives)
    distcd   : 4-digit distribution code — encodes the type
                 1xxx = cash dividend  (regular, extra, special, LT gain)
                 2xxx = stock dividend
                 3xxx = rights / warrants
                 4xxx = redemption / liquidation payout
                 5xxx = split / stock distribution
                 6xxx = recapitalization / reorganization
                 7xxx = merger / spinoff
    divamt   : dividend amount in $ (for cash divs)
    facpr    : price adjustment factor (for splits) — e.g. 4.0 for a 5-for-1
    facshr   : share adjustment factor (for splits)

Reference: https://wrds-www.wharton.upenn.edu/pages/support/manuals-and-overviews/crsp/stocks-and-indices/

Output
------
data/crsp/events.parquet
    columns: permno, ticker, comnam, event_date, distcd, event_type,
             divamt, facpr, facshr, dclrdt, rcrddt, paydt
    key:     (permno, event_date, distcd)
"""

from __future__ import annotations

from pathlib import Path

import pandas as pd

from crsp.connect import get_conn

ROOT = Path(__file__).resolve().parent.parent
CRSP_DIR = ROOT / "data" / "crsp"
CLEAN_DIR = ROOT / "data" / "clean"


# distcd first-digit → readable category
def _event_type(distcd) -> str:
    if pd.isna(distcd):
        return "unknown"
    d = int(distcd)
    if 1000 <= d < 2000:
        return "cash_dividend"
    if 2000 <= d < 3000:
        return "stock_dividend"
    if 3000 <= d < 4000:
        return "rights_warrants"
    if 4000 <= d < 5000:
        return "redemption"
    if 5000 <= d < 6000:
        return "split"
    if 6000 <= d < 7000:
        return "reorganization"
    if 7000 <= d < 8000:
        return "merger_spinoff"
    return "other"


def _get_window() -> tuple[str, str]:
    """Read the date range from our cleaned Massive panel."""
    p = CLEAN_DIR / "panel_long.parquet"
    if not p.exists():
        raise SystemExit(f"{p} not found. Run `python -m cleaning.clean` first.")
    df = pd.read_parquet(p)
    df["date"] = pd.to_datetime(df["date"])
    return (
        df["date"].min().date().isoformat(),
        df["date"].max().date().isoformat(),
    )


def _get_permnos() -> pd.DataFrame:
    """Load the S&P 500 historical membership from fetch_delisting output."""
    p = CRSP_DIR / "sp500_history.parquet"
    if not p.exists():
        raise SystemExit(
            f"{p} not found. Run `python -m crsp.fetch_delisting` first."
        )
    return pd.read_parquet(p)[["permno", "ticker", "comnam"]]


def main() -> None:
    CRSP_DIR.mkdir(parents=True, exist_ok=True)

    start, end = _get_window()
    print(f"[events] window: {start} → {end}")

    members = _get_permnos()
    permno_list = ", ".join(str(int(p)) for p in members["permno"].unique())
    print(f"[events] {members['permno'].nunique()} historical S&P 500 permnos")

    conn = get_conn()
    q = f"""
        SELECT permno, dclrdt, exdt, rcrddt, paydt,
               distcd, divamt, facpr, facshr
        FROM crsp.dsedist
        WHERE permno IN ({permno_list})
          AND exdt BETWEEN '{start}' AND '{end}'
    """
    print("[events] querying crsp.dsedist...")
    df = conn.raw_sql(q, date_cols=["dclrdt", "exdt", "rcrddt", "paydt"])
    conn.close()
    print(f"[events]   pulled {len(df):,} distribution events")

    # Attach ticker + company name for readability
    df = df.merge(members, on="permno", how="left")
    df["event_type"] = df["distcd"].map(_event_type)
    df = df.rename(columns={"exdt": "event_date"})

    out_cols = [
        "permno", "ticker", "comnam",
        "event_date", "distcd", "event_type",
        "divamt", "facpr", "facshr",
        "dclrdt", "rcrddt", "paydt",
    ]
    df = df[out_cols].sort_values(["event_date", "permno"])

    out = CRSP_DIR / "events.parquet"
    df.to_parquet(out, index=False)
    print(f"[events] wrote {out}")

    # Summary
    print("\n=== Events by category ===")
    print(df["event_type"].value_counts().to_string())
    print(f"\n  distinct tickers with ≥1 event: {df['ticker'].nunique()}")
    print(f"  event date range: {df['event_date'].min().date()} → "
          f"{df['event_date'].max().date()}")


if __name__ == "__main__":
    main()
