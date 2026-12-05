"""
Pull corporate bond data from WRDS for every S&P 500 historical member.

Uses two WRDS-official tables that save us hours of work:

  wrdsapps_link_crsp_bond.bondcrsp_link
      permno ↔ bond CUSIP linking table.
      WRDS pre-built this by matching CRSP issuers to Mergent FISD
      issuers — the hardest part of any stock-bond study, already done.

  wrdsapps_bondret.bondret
      Pre-computed MONTHLY bond returns (from TRACE-cleaned data).
      Reference: Dickerson, Julliard, Todorov (2023) "The Cross-Section
      of Corporate Bond Returns".

We also grab bond issue metadata from `fisd.fisd_issue` for issue-size
weighting when aggregating multi-bond issuers to firm-monthly returns.

Output
------
data/bonds/bond_link.parquet     : permno ↔ cusip mapping (our universe only)
data/bonds/bond_returns.parquet  : monthly bond returns for those cusips
data/bonds/bond_issues.parquet   : issue-level metadata (amount outstanding)
"""

from __future__ import annotations

from pathlib import Path

import pandas as pd

from crsp.connect import get_conn

ROOT = Path(__file__).resolve().parent.parent
BONDS_DIR = ROOT / "data" / "bonds"
CRSP_DIR = ROOT / "data" / "crsp"
CLEAN_DIR = ROOT / "data" / "clean"


def _preview_table(conn, library: str, table: str) -> None:
    """Print columns so we can see the exact schema before querying for real."""
    print(f"\n[preview] {library}.{table}")
    try:
        df = conn.raw_sql(f"SELECT * FROM {library}.{table} LIMIT 2")
        print(f"  columns ({len(df.columns)}): {list(df.columns)}")
    except Exception as e:
        print(f"  ERROR: {e}")


def _guess_col(cols, candidates) -> str | None:
    """First column matching any candidate (case-insensitive)."""
    lower = {c.lower(): c for c in cols}
    for cand in candidates:
        if cand.lower() in lower:
            return lower[cand.lower()]
    return None


def _get_window() -> tuple[str, str]:
    df = pd.read_parquet(CLEAN_DIR / "panel_long.parquet")
    df["date"] = pd.to_datetime(df["date"])
    return (
        df["date"].min().date().isoformat(),
        df["date"].max().date().isoformat(),
    )


def _get_permnos() -> list[int]:
    p = CRSP_DIR / "sp500_history.parquet"
    if not p.exists():
        raise SystemExit(
            f"{p} not found. Run `python -m crsp.fetch_delisting` first."
        )
    return sorted(pd.read_parquet(p)["permno"].dropna().astype(int).unique().tolist())


def main() -> None:
    BONDS_DIR.mkdir(parents=True, exist_ok=True)

    permnos = _get_permnos()
    start, end = _get_window()
    print(f"[bonds] window: {start} → {end}")
    print(f"[bonds] universe: {len(permnos)} historical S&P 500 permnos")

    conn = get_conn()

    # 1. Preview the two source tables so we know exact column names
    _preview_table(conn, "wrdsapps_link_crsp_bond", "bondcrsp_link")
    _preview_table(conn, "wrdsapps_bondret", "bondret")
    _preview_table(conn, "fisd", "fisd_issue")

    # 2. Pull the permno → cusip link table for our universe
    permno_list = ", ".join(str(p) for p in permnos)
    print(f"\n[bonds] querying bondcrsp_link for {len(permnos)} permnos...")
    link = conn.raw_sql(f"""
        SELECT * FROM wrdsapps_link_crsp_bond.bondcrsp_link
        WHERE permno IN ({permno_list})
    """)
    print(f"[bonds]   {len(link):,} link rows")
    if link.empty:
        raise SystemExit("No link rows returned — check bondcrsp_link schema.")

    cusip_col = _guess_col(link.columns, ["cusip", "bond_cusip", "issue_cusip"])
    permno_col = _guess_col(link.columns, ["permno"])
    if not cusip_col:
        raise SystemExit(
            f"No CUSIP column in link table. Columns: {list(link.columns)}"
        )
    print(f"[bonds]   link key: permno={permno_col}, cusip={cusip_col}")
    print(f"[bonds]   distinct permnos with ≥1 bond: {link[permno_col].nunique()}")
    print(f"[bonds]   distinct bond cusips: {link[cusip_col].nunique()}")

    cusips = sorted(link[cusip_col].dropna().unique().tolist())
    link.to_parquet(BONDS_DIR / "bond_link.parquet", index=False)

    # 3. Pull monthly bond returns for those cusips in our window.
    #    Guess the date column; bondret usually uses "date" (month-end).
    cusip_batch_size = 500  # avoid over-long IN clauses
    ret_frames = []
    print(f"\n[bonds] pulling bondret in batches of {cusip_batch_size} cusips...")
    for i in range(0, len(cusips), cusip_batch_size):
        batch = cusips[i:i + cusip_batch_size]
        cusip_str = "', '".join(batch)
        q = f"""
            SELECT * FROM wrdsapps_bondret.bondret
            WHERE cusip IN ('{cusip_str}')
              AND date BETWEEN '{start}' AND '{end}'
        """
        df = conn.raw_sql(q, date_cols=["date"])
        ret_frames.append(df)
        print(f"  batch {i // cusip_batch_size + 1}: "
              f"cusips {i}..{i + len(batch)} → {len(df):,} rows")

    ret = pd.concat(ret_frames, ignore_index=True) if ret_frames else pd.DataFrame()
    print(f"\n[bonds] bondret total: {len(ret):,} rows")
    if not ret.empty:
        print(f"[bonds]   columns: {list(ret.columns)}")
        print(f"[bonds]   distinct cusips with returns: {ret['cusip'].nunique()}")
    ret.to_parquet(BONDS_DIR / "bond_returns.parquet", index=False)

    # 4. Pull issue-level metadata (amount outstanding for weighting).
    print(f"\n[bonds] pulling fisd_issue metadata for those cusips...")
    issue_frames = []
    for i in range(0, len(cusips), cusip_batch_size):
        batch = cusips[i:i + cusip_batch_size]
        cusip_str = "', '".join(batch)
        # fisd.fisd_issue key is 'complete_cusip' (9-digit)
        q = f"""
            SELECT complete_cusip, issuer_id, offering_amt, offering_date,
                   maturity, coupon, security_level
            FROM fisd.fisd_issue
            WHERE complete_cusip IN ('{cusip_str}')
        """
        try:
            df = conn.raw_sql(q)
            issue_frames.append(df)
        except Exception as e:
            print(f"  batch {i // cusip_batch_size + 1}: ERROR {e}")
    issues = pd.concat(issue_frames, ignore_index=True) if issue_frames else pd.DataFrame()
    print(f"[bonds] fisd_issue total: {len(issues):,} rows")
    if not issues.empty:
        print(f"[bonds]   columns: {list(issues.columns)}")
    issues.to_parquet(BONDS_DIR / "bond_issues.parquet", index=False)

    conn.close()

    print("\n=== Summary ===")
    print(f"  bond_link.parquet    : {len(link):,} rows "
          f"({link[permno_col].nunique()} permnos, {len(cusips)} cusips)")
    print(f"  bond_returns.parquet : {len(ret):,} rows")
    print(f"  bond_issues.parquet  : {len(issues):,} rows")


if __name__ == "__main__":
    main()
