"""
Step 3, half 1: pull CRSP delisting info for every S&P 500 member — past OR
present — that ever traded during our window.

CRSP tables used
----------------
- crsp.msedelist  : one row per PERMNO that ever delisted
                    fields: permno, dlstdt (delisting date),
                            dlstcd (delisting code, categorical),
                            dlret  (delisting return, if any)
- crsp.msp500list : historical S&P 500 membership
                    fields: permno, start (index-add date),
                            ending (index-remove date, NULL = still in)

Delisting code cheat-sheet (top-level buckets)
----------------------------------------------
- 100        : still active (should not appear in msedelist)
- 200-299    : merged / acquired
- 300-399    : exchange, ADR / cert conversion
- 400-499    : liquidated
- 500        : failure to meet exchange requirements
- 550-599    : dropped by exchange
- 600-899    : various other delistings (bankruptcy, insufficient capital, etc.)
- 900        : never traded (rare)

Reference: https://wrds-www.wharton.upenn.edu/pages/support/manuals-and-overviews/crsp/stocks-and-indices/

Output
------
data/crsp/sp500_history.parquet
    columns: permno, ticker, comnam, sp_start, sp_end, dlstdt, dlstcd, dlret,
             is_still_in_sp500, is_delisted, delisting_bucket
    key:     permno
    scope:   every PERMNO that was in the S&P 500 at any point during the
             cleaned-panel window.
"""

from __future__ import annotations

from pathlib import Path

import pandas as pd

from crsp.connect import get_conn

ROOT = Path(__file__).resolve().parent.parent
CLEAN_DIR = ROOT / "data" / "clean"
CRSP_DIR = ROOT / "data" / "crsp"


# Map raw dlstcd (int) → human-readable bucket
DELISTING_BUCKETS = {
    range(100, 199): "active",
    range(200, 300): "merger_or_acquisition",
    range(300, 400): "exchange_or_adr_conversion",
    range(400, 500): "liquidation",
    range(500, 600): "delisted_by_exchange",
    range(600, 700): "bankruptcy_or_insolvency",
    range(700, 900): "other_delisting",
    range(900, 1000): "never_traded",
}


def _bucket_of(code) -> str:
    if pd.isna(code):
        return "active"
    code = int(code)
    for rng, name in DELISTING_BUCKETS.items():
        if code in rng:
            return name
    return "unknown"


def _get_window() -> tuple[str, str]:
    """Read the date range from our cleaned Massive panel."""
    panel = pd.read_parquet(CLEAN_DIR / "panel_long.parquet")
    panel["date"] = pd.to_datetime(panel["date"])
    return (
        panel["date"].min().date().isoformat(),
        panel["date"].max().date().isoformat(),
    )


def main() -> None:
    CRSP_DIR.mkdir(parents=True, exist_ok=True)

    start, end = _get_window()
    print(f"[crsp] our data window: {start} → {end}")
    print(
        "[crsp] pulling every PERMNO that was in the S&P 500 at ANY point "
        "during (or before ending inside) that window."
    )

    conn = get_conn()

    # 1. Historical S&P 500 membership
    q_membership = f"""
        SELECT permno,
               start   AS sp_start,
               ending  AS sp_end
        FROM crsp.msp500list
        WHERE (ending >= '{start}' OR ending IS NULL)
          AND start  <= '{end}'
    """
    print("[crsp] querying msp500list...")
    members = conn.raw_sql(q_membership, date_cols=["sp_start", "sp_end"])
    print(f"[crsp]   {len(members)} membership rows across "
          f"{members['permno'].nunique()} PERMNOs")

    # 2. Ticker + company name for each PERMNO (latest snapshot per PERMNO)
    permno_list = ", ".join(str(int(p)) for p in members["permno"].unique())
    q_names = f"""
        SELECT permno, ticker, comnam, namedt, nameenddt
        FROM crsp.stocknames
        WHERE permno IN ({permno_list})
    """
    print("[crsp] querying stocknames...")
    names = conn.raw_sql(q_names, date_cols=["namedt", "nameenddt"])
    # Keep the last name range per PERMNO
    names = names.sort_values(["permno", "nameenddt"]).groupby("permno").tail(1)
    print(f"[crsp]   {len(names)} name records (last-per-permno)")

    # 3. Delisting info for each PERMNO
    q_delist = f"""
        SELECT permno, dlstdt, dlstcd, dlret
        FROM crsp.msedelist
        WHERE permno IN ({permno_list})
    """
    print("[crsp] querying msedelist...")
    delist = conn.raw_sql(q_delist, date_cols=["dlstdt"])
    print(f"[crsp]   {len(delist)} delisting records")

    conn.close()

    # 4. Merge everything
    out = (
        members.merge(names[["permno", "ticker", "comnam"]], on="permno", how="left")
        .merge(delist, on="permno", how="left")
    )

    # 5. Flags — CRSP semantic quirks we learned the hard way:
    #    a) `sp_end` uses a SENTINEL DATE (max value in the table, typically
    #       the release date of msp500list, e.g. 2024-12-31) to mean "still
    #       in the S&P 500", NOT NULL. So we treat rows whose sp_end equals
    #       the max sp_end as still-current members.
    #    b) `dlstcd == 100` means the stock is STILL ACTIVE — CRSP always
    #       populates dlstcd/dlstdt for every stock, not just delisted ones.
    #       Only codes >= 200 represent actual delisting events.
    sentinel = out["sp_end"].max()
    out["is_still_in_sp500"] = out["sp_end"] >= sentinel

    out["is_delisted"] = out["dlstcd"].notna() & (out["dlstcd"] >= 200)
    out["delisting_bucket"] = out["dlstcd"].map(_bucket_of)

    out_cols = [
        "permno", "ticker", "comnam",
        "sp_start", "sp_end",
        "dlstdt", "dlstcd", "dlret",
        "is_still_in_sp500", "is_delisted", "delisting_bucket",
    ]
    out = out[out_cols].sort_values("permno").reset_index(drop=True)

    out_path = CRSP_DIR / "sp500_history.parquet"
    out.to_parquet(out_path, index=False)
    print(f"\n[crsp] wrote {out_path}  ({len(out)} rows)")

    # 5. Summary
    print("\n=== Historical membership summary ===")
    print(f"  Currently in S&P 500:      {int(out['is_still_in_sp500'].sum())}")
    print(f"  Left the index in-window:  {int((~out['is_still_in_sp500']).sum())}")
    print(f"  Ever delisted:             {int(out['is_delisted'].sum())}")
    print("\n  Delisting breakdown (bucket):")
    print(out["delisting_bucket"].value_counts().to_string())


if __name__ == "__main__":
    main()
