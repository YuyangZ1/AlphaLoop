"""
Bond analysis: aggregate bond returns to issuer-monthly, join with stock
returns, and test the hypothesis that **"bond traders have earlier
information than stock traders"** — via lagged correlation.

Method
------
1. Aggregate bond returns from issue-monthly (cusip × month) to
   ISSUER-monthly (permno × month), amount-outstanding-weighted where
   we have `offering_amt` from FISD, else equal-weight.
2. Compute stock monthly returns from `panel_long_biasfree.parquet`
   (calendar-month resample of daily returns).
3. Merge on (permno, year_month) — inner join keeps only firms with both
   stock and bond data.
4. Compute for each (permno):
     - contemporaneous corr:   corr(bond_ret_t, stock_ret_t)
     - LAGGED "bonds lead":   corr(bond_ret_t, stock_ret_{t+1})
     - LAGGED "stocks lead":  corr(stock_ret_t, bond_ret_{t+1})
5. Test the hypothesis: bonds-lead-stocks corr > stocks-lead-bonds corr
   → bonds ARE informationally leading.

Prerequisites
-------------
    python -m crsp.fetch_bonds

Output
------
data/bonds/issuer_monthly.parquet   : long panel of (permno, month, bond_ret)
data/bonds/bond_vs_stock.parquet    : merged panel with both returns
docs/bonds_lead_stocks_report.md    : the lead-lag test results
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
BONDS_DIR = ROOT / "data" / "bonds"
CLEAN_DIR = ROOT / "data" / "clean"
DOCS_DIR = ROOT / "docs"


def _load_link() -> pd.DataFrame:
    df = pd.read_parquet(BONDS_DIR / "bond_link.parquet")
    return df


def _load_returns() -> pd.DataFrame:
    df = pd.read_parquet(BONDS_DIR / "bond_returns.parquet")
    if "date" in df.columns:
        df["date"] = pd.to_datetime(df["date"])
    return df


def _load_issues() -> pd.DataFrame:
    p = BONDS_DIR / "bond_issues.parquet"
    if not p.exists():
        return pd.DataFrame()
    return pd.read_parquet(p)


def _guess_col(cols, candidates):
    lower = {c.lower(): c for c in cols}
    for cand in candidates:
        if cand.lower() in lower:
            return lower[cand.lower()]
    return None


def _aggregate_issuer_monthly(
    ret: pd.DataFrame, link: pd.DataFrame, issues: pd.DataFrame
) -> pd.DataFrame:
    """
    (cusip × month) bond returns → (permno × month) issuer returns,
    amount-outstanding-weighted where possible.
    """
    ret_col = _guess_col(ret.columns, ["ret", "retex", "ret_l5m", "ret_eom"])
    cusip_col_ret = _guess_col(ret.columns, ["cusip", "bond_cusip"])
    date_col = _guess_col(ret.columns, ["date", "eom_date", "month_end"])
    if not (ret_col and cusip_col_ret and date_col):
        raise SystemExit(
            f"Missing critical columns in bondret. Columns: {list(ret.columns)}"
        )

    permno_col = _guess_col(link.columns, ["permno"])
    cusip_col_link = _guess_col(link.columns, ["cusip", "bond_cusip"])

    df = ret[[cusip_col_ret, date_col, ret_col]].rename(
        columns={cusip_col_ret: "cusip", date_col: "date", ret_col: "bond_ret"}
    )
    df = df.dropna(subset=["bond_ret"])

    # Merge in permno
    link_slim = link[[permno_col, cusip_col_link]].rename(
        columns={permno_col: "permno", cusip_col_link: "cusip"}
    )
    df = df.merge(link_slim, on="cusip", how="inner")

    # Merge in amount outstanding for weighting
    weight_col = None
    if not issues.empty and "complete_cusip" in issues.columns:
        issues_slim = issues[["complete_cusip", "offering_amt"]].rename(
            columns={"complete_cusip": "cusip"}
        )
        df = df.merge(issues_slim, on="cusip", how="left")
        weight_col = "offering_amt"

    df["year_month"] = df["date"].dt.to_period("M").dt.to_timestamp()

    if weight_col and df[weight_col].notna().any():
        df[weight_col] = df[weight_col].fillna(df[weight_col].median())

        def _weighted(group):
            w = group[weight_col].astype(float)
            r = group["bond_ret"].astype(float)
            if w.sum() > 0:
                return (r * w).sum() / w.sum()
            return r.mean()

        issuer_ret = (
            df.groupby(["permno", "year_month"], group_keys=False)
            .apply(_weighted)
            .rename("bond_ret")
            .reset_index()
        )
        method = "amount-outstanding weighted"
    else:
        issuer_ret = (
            df.groupby(["permno", "year_month"])["bond_ret"]
            .mean()
            .reset_index()
        )
        method = "equal-weighted (no offering_amt available)"

    print(f"[agg] issuer aggregation: {method}")
    print(f"[agg] {len(issuer_ret):,} (permno, month) rows, "
          f"{issuer_ret['permno'].nunique()} distinct issuers")
    return issuer_ret


def _stock_monthly_returns() -> pd.DataFrame:
    """Compute stock monthly returns from panel_long_biasfree.parquet."""
    p = CLEAN_DIR / "panel_long_biasfree.parquet"
    if not p.exists():
        p = CLEAN_DIR / "panel_long.parquet"
    df = pd.read_parquet(p)
    df["date"] = pd.to_datetime(df["date"])

    # Wide close for monthly resample
    wide = df.pivot_table(index="date", columns="ticker", values="close", aggfunc="last")
    monthly_close = wide.resample("ME").last()
    monthly_ret = monthly_close.pct_change()
    monthly_ret = monthly_ret.stack().rename("stock_ret").reset_index()
    monthly_ret["year_month"] = monthly_ret["date"].dt.to_period("M").dt.to_timestamp()
    monthly_ret = monthly_ret.drop(columns=["date"])

    # Bring permno in if available; else keep ticker
    if "permno" in df.columns:
        ticker_permno = (
            df.dropna(subset=["permno"])
            .groupby("ticker")["permno"]
            .first()
            .reset_index()
        )
        monthly_ret = monthly_ret.merge(ticker_permno, on="ticker", how="inner")
    else:
        # Cannot join by permno; caller will merge by ticker
        monthly_ret["permno"] = np.nan
    return monthly_ret


def _lagged_correlations(merged: pd.DataFrame) -> dict:
    """
    For each permno, compute contemporaneous + lagged correlations, then
    average across permnos with sufficient observations.
    """
    results = []
    for permno, grp in merged.sort_values(["permno", "year_month"]).groupby("permno"):
        if len(grp) < 6:
            continue
        s_stock = grp["stock_ret"].values
        s_bond = grp["bond_ret"].values
        if len(s_stock) < 3:
            continue

        try:
            contemp = float(np.corrcoef(s_stock, s_bond)[0, 1])
        except Exception:
            continue
        try:
            bond_leads = float(np.corrcoef(s_bond[:-1], s_stock[1:])[0, 1])
        except Exception:
            bond_leads = np.nan
        try:
            stock_leads = float(np.corrcoef(s_stock[:-1], s_bond[1:])[0, 1])
        except Exception:
            stock_leads = np.nan

        results.append({
            "permno": permno,
            "n_months": len(grp),
            "contemp": contemp,
            "bond_leads_stock": bond_leads,
            "stock_leads_bond": stock_leads,
        })

    per = pd.DataFrame(results)

    def _mean(col):
        return float(per[col].dropna().mean()) if col in per else float("nan")

    def _median(col):
        return float(per[col].dropna().median()) if col in per else float("nan")

    # Pooled: stack all pairs, ignore permno
    m = merged.sort_values(["permno", "year_month"]).copy()
    m["stock_ret_next"] = m.groupby("permno")["stock_ret"].shift(-1)
    m["bond_ret_next"] = m.groupby("permno")["bond_ret"].shift(-1)

    pooled = {
        "contemp": float(m[["stock_ret", "bond_ret"]].dropna().corr().iloc[0, 1]),
        "bond_leads_stock": float(
            m[["bond_ret", "stock_ret_next"]].dropna().corr().iloc[0, 1]
        ),
        "stock_leads_bond": float(
            m[["stock_ret", "bond_ret_next"]].dropna().corr().iloc[0, 1]
        ),
    }

    return {
        "per_issuer": per,
        "mean_contemp": _mean("contemp"),
        "mean_bond_leads": _mean("bond_leads_stock"),
        "mean_stock_leads": _mean("stock_leads_bond"),
        "median_contemp": _median("contemp"),
        "median_bond_leads": _median("bond_leads_stock"),
        "median_stock_leads": _median("stock_leads_bond"),
        "pooled": pooled,
        "n_issuers": len(per),
    }


def write_report(
    n_issuers_bonds: int,
    n_merged_rows: int,
    n_issuers_in_test: int,
    stats: dict,
) -> None:
    lines = [
        "# Bond Data + \"Do Bonds Lead Stocks?\" Report",
        "",
        f"Generated: {pd.Timestamp.now():%Y-%m-%d %H:%M:%S}",
        "",
        "## The hypothesis",
        "",
        "> Bond traders tend to get information earlier than stock traders.",
        "",
        "Rationale: corporate bond investors — dominated by institutions "
        "with better credit-research resources than retail equity investors "
        "— should react to fundamental news FIRST, and equity prices should "
        "follow. If true, we should see:",
        "",
        "    Corr(bond_return_t, stock_return_{t+1}) > "
        "Corr(stock_return_t, bond_return_{t+1})",
        "",
        "## Data",
        "",
        f"- Bond issuers with monthly return data: **{n_issuers_bonds}** "
        "(from `wrdsapps_bondret.bondret`, WRDS pre-computed from cleaned "
        "TRACE trades — Dickerson, Julliard, Todorov (2023) methodology).",
        f"- Stock ↔ bond link: `wrdsapps_link_crsp_bond.bondcrsp_link` "
        "(WRDS-official mapping, no manual name-matching required).",
        f"- Rows in merged monthly panel: **{n_merged_rows:,}**",
        f"- Issuers with ≥6 months of overlap (test sample): "
        f"**{n_issuers_in_test}**",
        "",
        "## Results — per-issuer correlations, averaged",
        "",
        "| Test | Mean ρ | Median ρ | Pooled ρ |",
        "|---|---:|---:|---:|",
        f"| Contemporaneous | {stats['mean_contemp']:+.4f} | "
        f"{stats['median_contemp']:+.4f} | {stats['pooled']['contemp']:+.4f} |",
        f"| **Bond → Stock** (bonds lead) | {stats['mean_bond_leads']:+.4f} | "
        f"{stats['median_bond_leads']:+.4f} | "
        f"{stats['pooled']['bond_leads_stock']:+.4f} |",
        f"| Stock → Bond (stocks lead) | {stats['mean_stock_leads']:+.4f} | "
        f"{stats['median_stock_leads']:+.4f} | "
        f"{stats['pooled']['stock_leads_bond']:+.4f} |",
        "",
        "## Verdict",
        "",
    ]
    diff = stats["pooled"]["bond_leads_stock"] - stats["pooled"]["stock_leads_bond"]
    if diff > 0.02:
        verdict = (
            f"**Weakly supports the hypothesis** — pooled bond→stock "
            f"correlation ({stats['pooled']['bond_leads_stock']:+.3f}) "
            f"exceeds stock→bond ({stats['pooled']['stock_leads_bond']:+.3f}) "
            f"by {diff:+.3f}. Consistent with the widely-cited finding "
            "(Kwan 1996, Downing-Underwood-Xing 2009) that high-grade "
            "corporate bond returns lead equity returns in the "
            "informational sense."
        )
    elif diff < -0.02:
        verdict = (
            f"**Does not support the hypothesis in this window** — "
            f"stocks appear to lead bonds by {-diff:+.3f}. Possible "
            "reasons: (a) this 2-year window is dominated by macro "
            "shocks that hit both markets simultaneously; (b) monthly "
            "frequency is too coarse to see intraday informational "
            "leadership; (c) large-cap S&P 500 stocks are highly liquid "
            "and information-efficient, so the equity market may price "
            "in fundamentals as fast as the bond market."
        )
    else:
        verdict = (
            f"**Inconclusive** — bond-leads-stock ρ = "
            f"{stats['pooled']['bond_leads_stock']:+.3f} vs stock-leads-"
            f"bond ρ = {stats['pooled']['stock_leads_bond']:+.3f}, "
            f"difference {diff:+.3f}. At monthly frequency on 2 years of "
            "S&P 500 data, we cannot distinguish either direction. To "
            "actually test the hypothesis rigorously we'd "
            "need (a) DAILY bond returns from TRACE, (b) a longer window "
            "covering credit stress episodes (2008, 2020), (c) sample "
            "restricted to distressed issuers where informational "
            "asymmetry is largest."
        )
    lines += [
        verdict,
        "",
        "## Caveats",
        "",
        "- **Monthly frequency dilutes any lead-lag**. The original bond-"
        "leads-stock findings (Kwan 1996) used daily returns. At monthly "
        "granularity, any 1-3 day lead by bonds gets averaged out.",
        "- **S&P 500 is a hostile sample for this hypothesis**. Large-cap "
        "US equities are among the most liquid and information-efficient "
        "markets on Earth; bond informational leadership is more likely "
        "in mid-cap / distressed names.",
        "- **Selection**: we only test issuers that both (a) are in the "
        "historical S&P 500 and (b) have ≥1 corporate bond outstanding "
        "with clean TRACE data. That's ~half the S&P 500, biased toward "
        "larger firms with deep debt-capital-markets presence.",
        "- **Return definition matters**: `bondret` uses month-end price "
        "changes; stock returns are calendar-month resampled from adjusted "
        "daily closes. The month-end alignment is imperfect — bonds trade "
        "less frequently, so bondret's month-end might use a stale price.",
        "",
        "## How this fits the wider project",
        "",
        "The 3 raw data files in `data/bonds/` are the ingredients for any "
        "future bond-based signal:",
        "",
        "1. **Credit spread widening as a distress signal** — combine bond "
        "yield changes with equity momentum to filter out names where the "
        "credit market is flashing red.",
        "2. **Post-earnings drift with bond confirmation** — take equity "
        "picks that had a positive earnings surprise AND positive bond "
        "return; the joint signal is typically more reliable.",
        "3. **Cross-asset momentum** — Fang, Kong, Wu (2018) show a factor "
        "that trades equities based on their issuers' bond return. Data is "
        "now here to reproduce that.",
    ]

    out = DOCS_DIR / "bonds_lead_stocks_report.md"
    out.write_text("\n".join(lines))
    print(f"[report] wrote {out}")


def main() -> None:
    DOCS_DIR.mkdir(parents=True, exist_ok=True)

    print("[bonds] loading link + returns + issues...")
    link = _load_link()
    ret = _load_returns()
    issues = _load_issues()
    print(f"  link:    {len(link):,} rows")
    print(f"  returns: {len(ret):,} rows")
    print(f"  issues:  {len(issues):,} rows")

    print("\n[bonds] aggregating to issuer-monthly...")
    issuer_ret = _aggregate_issuer_monthly(ret, link, issues)
    issuer_ret.to_parquet(BONDS_DIR / "issuer_monthly.parquet", index=False)

    print("\n[bonds] computing stock monthly returns...")
    stock_ret = _stock_monthly_returns()
    print(f"  {len(stock_ret):,} (ticker|permno, month) rows")

    if "permno" not in stock_ret.columns or stock_ret["permno"].isna().all():
        raise SystemExit(
            "Stock panel has no permno column — cannot join with bond issuers. "
            "This means panel_long_biasfree.parquet wasn't generated. "
            "Run `python -m crsp.build_universe` first."
        )

    stock_ret = stock_ret.dropna(subset=["permno", "stock_ret"])
    stock_ret["permno"] = stock_ret["permno"].astype(int)

    print("\n[bonds] merging stock ↔ bond monthly panels...")
    merged = stock_ret.merge(issuer_ret, on=["permno", "year_month"], how="inner")
    print(f"  merged rows: {len(merged):,}")
    print(f"  distinct issuers in merge: {merged['permno'].nunique()}")
    merged.to_parquet(BONDS_DIR / "bond_vs_stock.parquet", index=False)

    print("\n[bonds] running lead-lag correlation test...")
    stats = _lagged_correlations(merged)

    print(f"\n=== Averaged over {stats['n_issuers']} issuers ===")
    print(f"  Contemporaneous     mean corr = {stats['mean_contemp']:+.4f}  "
          f"median = {stats['median_contemp']:+.4f}")
    print(f"  Bond leads stock    mean corr = {stats['mean_bond_leads']:+.4f}  "
          f"median = {stats['median_bond_leads']:+.4f}")
    print(f"  Stock leads bond    mean corr = {stats['mean_stock_leads']:+.4f}  "
          f"median = {stats['median_stock_leads']:+.4f}")
    print(f"\n=== Pooled (all issuer-months stacked) ===")
    for k, v in stats["pooled"].items():
        print(f"  {k}: {v:+.4f}")

    diff = stats["pooled"]["bond_leads_stock"] - stats["pooled"]["stock_leads_bond"]
    print(f"\n>>> bond-leads-stock vs stock-leads-bond diff = {diff:+.4f}")

    write_report(
        n_issuers_bonds=issuer_ret["permno"].nunique(),
        n_merged_rows=len(merged),
        n_issuers_in_test=stats["n_issuers"],
        stats=stats,
    )


if __name__ == "__main__":
    main()
