"""
Step 3, half 2: rebuild the trading universe from CRSP historical membership,
merge with our existing Massive panel, and add explicit bias flags.

Prerequisites
-------------
    python -m crsp.fetch_delisting   # writes data/crsp/sp500_history.parquet
    python -m crsp.fetch_daily       # writes data/crsp/crsp_daily.parquet

What this does
--------------
1. Load the historical S&P 500 membership from CRSP.
2. Load our current Massive-based panel_long.
3. For every PERMNO in the CRSP membership, decide whether:
     (a) it's in our Massive panel already (active current member) → keep as-is
     (b) it's not in our Massive panel BUT it delisted during the window
         (survivorship-bias source) → pull its CRSP price history and splice it in
4. Emit an expanded panel and update the universe CSV.

Output
------
data/clean/panel_long_biasfree.parquet
    Same schema as panel_long.parquet PLUS:
      - permno              : CRSP persistent ID
      - is_delisted         : bool
      - delisting_date      : date (NaT if still active)
      - delisting_bucket    : merger_or_acquisition, bankruptcy_or_insolvency, ...
      - is_ever_in_sp500    : bool (all True by construction here)
      - is_current_sp500    : bool

universe/sp500_constituents_biasfree.csv
    Historical S&P 500 membership: one row per PERMNO ever in the index during
    the window, with (ticker, company_name, is_still_in_sp500, delisting_date).

docs/survivorship_bias_report.md
    Human-readable summary: how many delisted names we added, what fraction of
    the universe was hidden by survivorship bias, breakdown by delisting reason.
"""

from __future__ import annotations

from pathlib import Path

import pandas as pd

from crsp.connect import get_conn

ROOT = Path(__file__).resolve().parent.parent
CLEAN_DIR = ROOT / "data" / "clean"
CRSP_DIR = ROOT / "data" / "crsp"
UNIVERSE_DIR = ROOT / "universe"
DOCS_DIR = ROOT / "docs"


def _load_massive_panel() -> pd.DataFrame:
    df = pd.read_parquet(CLEAN_DIR / "panel_long.parquet")
    df["date"] = pd.to_datetime(df["date"])
    return df


def _load_membership() -> pd.DataFrame:
    path = CRSP_DIR / "sp500_history.parquet"
    if not path.exists():
        raise SystemExit(
            f"{path} not found. Run `python -m crsp.fetch_delisting` first."
        )
    return pd.read_parquet(path)


def _load_crsp_daily() -> pd.DataFrame:
    path = CRSP_DIR / "crsp_daily.parquet"
    if not path.exists():
        raise SystemExit(
            f"{path} not found. Run `python -m crsp.fetch_daily` first."
        )
    df = pd.read_parquet(path)
    df["date"] = pd.to_datetime(df["date"])
    return df


def _fetch_missing_permnos(missing_permnos: list[int], start, end) -> pd.DataFrame:
    """
    Pull CRSP daily for PERMNOs that our first fetch_daily run didn't cover.

    This happens when a company delisted BEFORE our Massive universe was
    snapshotted, so its ticker was never in universe/sp500_constituents.csv
    and fetch_daily didn't ask for it.
    """
    if not missing_permnos:
        return pd.DataFrame()

    conn = get_conn()
    permno_list = ", ".join(str(int(p)) for p in missing_permnos)
    q = f"""
        SELECT d.permno, s.ticker,
               d.date, d.openprc AS open, d.askhi AS high, d.bidlo AS low,
               d.prc AS close, d.vol AS volume, d.ret
        FROM crsp.dsf d
        LEFT JOIN LATERAL (
            SELECT ticker FROM crsp.stocknames
            WHERE permno = d.permno
              AND d.date BETWEEN namedt AND nameenddt
            LIMIT 1
        ) s ON true
        WHERE d.permno IN ({permno_list})
          AND d.date BETWEEN '{start}' AND '{end}'
    """
    print(f"[crsp] pulling {len(missing_permnos)} missing delisted PERMNOs...")
    df = conn.raw_sql(q, date_cols=["date"])
    conn.close()

    # CRSP negative prc = quote midpoint (no trade). Take abs and flag zero-vol.
    for col in ("open", "high", "low", "close"):
        df[col] = df[col].abs()
    df["vwap"] = df["close"]  # CRSP doesn't have VWAP; use close as placeholder
    print(f"[crsp]   pulled {len(df):,} rows")
    return df


def main() -> None:
    DOCS_DIR.mkdir(parents=True, exist_ok=True)

    print("[universe] loading current Massive panel...")
    massive = _load_massive_panel()
    start = massive["date"].min().date().isoformat()
    end = massive["date"].max().date().isoformat()
    print(f"[universe]   window: {start} → {end}, "
          f"{massive['ticker'].nunique()} tickers")

    print("[universe] loading CRSP historical S&P 500 membership...")
    members = _load_membership()
    print(f"[universe]   {len(members)} PERMNOs ever in-index during window")

    print("[universe] loading CRSP daily (fetch_daily output)...")
    crsp_daily = _load_crsp_daily()
    print(f"[universe]   {len(crsp_daily):,} rows, "
          f"{crsp_daily['permno'].nunique()} PERMNOs")

    # 1. Which PERMNOs from the historical membership are we MISSING?
    have_permnos = set(crsp_daily["permno"].unique())
    all_permnos = set(members["permno"].unique())
    missing = sorted(all_permnos - have_permnos)
    print(
        f"[universe]   permnos in membership but not in fetch_daily: "
        f"{len(missing)}"
    )

    # 2. Pull them from CRSP
    extra = _fetch_missing_permnos(missing, start, end)
    if not extra.empty:
        # Align columns with crsp_daily so we can concat
        crsp_all = pd.concat(
            [
                crsp_daily.assign(vwap=crsp_daily["close"]),
                extra[
                    ["ticker", "permno", "date", "open", "high", "low",
                     "close", "volume", "vwap", "ret"]
                ],
            ],
            ignore_index=True,
        )
    else:
        crsp_all = crsp_daily.assign(vwap=crsp_daily["close"])

    # 3. Build the merged bias-free panel.
    #    Rule: prefer Massive for a (ticker, date) if it exists (this is
    #    what our existing pipeline was validated on); backfill from CRSP
    #    for PERMNOs Massive doesn't have.
    massive_keys = set(zip(massive["ticker"], massive["date"], strict=True))
    crsp_only = crsp_all[
        ~crsp_all.apply(
            lambda r: (r["ticker"], pd.Timestamp(r["date"])) in massive_keys,
            axis=1,
        )
    ].copy()
    print(f"[universe]   Massive rows retained:  {len(massive):,}")
    print(f"[universe]   CRSP-only rows added:   {len(crsp_only):,}")

    # Massive doesn't have PERMNO — join it in from stocknames-derived map
    permno_map = (
        crsp_all[["ticker", "permno"]].drop_duplicates("ticker").set_index("ticker")
    )
    massive["permno"] = massive["ticker"].map(permno_map["permno"])

    # 4. Attach the bias flags
    flag_cols = ["permno", "is_delisted", "dlstdt", "delisting_bucket",
                 "is_still_in_sp500"]
    flags = members[flag_cols].rename(
        columns={
            "dlstdt": "delisting_date",
            "is_still_in_sp500": "is_current_sp500",
        }
    )
    flags["is_ever_in_sp500"] = True

    combined = pd.concat(
        [massive[["ticker", "permno", "date", "open", "high", "low",
                  "close", "volume", "vwap"]],
         crsp_only[["ticker", "permno", "date", "open", "high", "low",
                    "close", "volume", "vwap"]]],
        ignore_index=True,
    )
    combined = combined.merge(flags, on="permno", how="left")
    combined["is_ever_in_sp500"] = combined["is_ever_in_sp500"].fillna(False)
    combined["is_current_sp500"] = combined["is_current_sp500"].fillna(False)
    combined["is_delisted"] = combined["is_delisted"].fillna(False)
    combined["delisting_bucket"] = combined["delisting_bucket"].fillna("active")

    combined = combined.sort_values(["ticker", "date"]).reset_index(drop=True)

    # 5. Persist
    out_panel = CLEAN_DIR / "panel_long_biasfree.parquet"
    combined.to_parquet(out_panel, index=False)
    print(f"\n[universe] wrote {out_panel}  ({len(combined):,} rows, "
          f"{combined['ticker'].nunique()} tickers)")

    # Historical universe CSV
    hist = (
        members[["permno", "ticker", "comnam", "is_still_in_sp500",
                 "is_delisted", "dlstdt", "delisting_bucket"]]
        .rename(columns={
            "comnam": "company_name",
            "dlstdt": "delisting_date",
        })
    )
    out_universe = UNIVERSE_DIR / "sp500_constituents_biasfree.csv"
    hist.to_csv(out_universe, index=False)
    print(f"[universe] wrote {out_universe}  ({len(hist)} rows)")

    # 6. Report
    n_current = int(members["is_still_in_sp500"].sum())
    n_left = int((~members["is_still_in_sp500"]).sum())
    n_delisted = int(members["is_delisted"].sum())
    bucket_counts = members["delisting_bucket"].value_counts().to_dict()

    hidden_frac = n_delisted / len(members) if len(members) else 0.0

    report = [
        "# Survivorship Bias Report",
        "",
        f"Generated: {pd.Timestamp.now():%Y-%m-%d %H:%M:%S}",
        f"Window:    {start} → {end}",
        "",
        "## Headline",
        "",
        f"- **{n_delisted}** tickers were in the S&P 500 at some point during the "
        f"window but had DELISTED by end.",
        f"- That is **{hidden_frac:.1%}** of the historical universe — the exact "
        f"fraction that the old \"current-membership\" universe was hiding.",
        f"- **{n_left}** tickers left the index in-window (not necessarily delisted; "
        f"could be merged into another index member).",
        f"- **{n_current}** are still in the S&P 500 today.",
        "",
        "## Delisting-reason breakdown",
        "",
    ]
    for bucket, n in sorted(bucket_counts.items(), key=lambda kv: -kv[1]):
        report.append(f"- **{bucket}**: {n}")
    report += [
        "",
        "## What changed",
        "",
        "- `data/clean/panel_long_biasfree.parquet` is the new master panel.",
        "  Same schema as `panel_long.parquet` plus `permno`, `is_delisted`, "
        "`delisting_date`, `delisting_bucket`, `is_ever_in_sp500`, `is_current_sp500`.",
        "- `universe/sp500_constituents_biasfree.csv` replaces the "
        "Wikipedia-current CSV as the source of truth for who was ever in the index.",
        "",
        "## Next steps",
        "",
        "1. Re-run the OOS backtest on the biasfree panel and compare to the "
        "biased run — the drop (if any) is the survivorship bias.",
        "2. **Blocked for now**: CRSP S&P 500 membership ends 2024-12-31, before "
        "the OOS window, so OOS eligibility cannot be checked point-in-time. "
        "See `docs/biasfree_strategy_rerun_report.md`.",
        "3. Unblock by extending the window back into the CRSP-covered period "
        "(e.g. 2000–2024) or sourcing post-2024 index membership.",
    ]
    out_report = DOCS_DIR / "survivorship_bias_report.md"
    out_report.write_text("\n".join(report))
    print(f"[universe] wrote {out_report}")

    print("\n=== Headline ===")
    print(f"  historical members: {len(members)}")
    print(f"  currently in S&P:   {n_current}")
    print(f"  delisted in-window: {n_delisted}  ({hidden_frac:.1%} hidden)")


if __name__ == "__main__":
    main()
