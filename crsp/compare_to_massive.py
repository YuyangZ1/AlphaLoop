"""
Step 2, half 2: field-by-field comparison of Massive vs CRSP daily bars.

Prerequisites
-------------
    python -m crsp.fetch_daily      # writes data/crsp/crsp_daily.parquet

Then this script joins on (ticker, date) and reports, per field:
  - Number of matched rows
  - Mean absolute error (MAE)
  - Max absolute error (with the (ticker, date) that produced it)
  - Correlation

Output
------
1. Console table (headline diff numbers).
2. data/crsp/comparison.parquet — long-format diff at (ticker, date, field)
   for follow-up drill-down.
3. reports/crsp_validation_report.md — human-readable summary report.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
CLEAN_DIR = ROOT / "data" / "clean"
CRSP_DIR = ROOT / "data" / "crsp"
REPORTS_DIR = ROOT / "reports"

# Fields to compare. CRSP has adjusted vs unadjusted; we always use the
# adjusted forms (matches our Massive `adjusted=true` setting).
COMPARE_FIELDS = ["open", "high", "low", "close", "volume"]

# Tolerance below which we call a difference "material". A few thousandths
# of a percent on price is almost certainly rounding, not a real disagreement.
PRICE_TOLERANCE = 0.005      # 0.5% relative
VOLUME_TOLERANCE = 0.01      # 1% relative


def _load_massive() -> pd.DataFrame:
    df = pd.read_parquet(CLEAN_DIR / "panel_long.parquet")
    df["date"] = pd.to_datetime(df["date"])
    return df[["ticker", "date"] + COMPARE_FIELDS].rename(
        columns={c: f"{c}_mass" for c in COMPARE_FIELDS}
    )


def _load_crsp() -> pd.DataFrame:
    path = CRSP_DIR / "crsp_daily.parquet"
    if not path.exists():
        raise SystemExit(
            f"{path} not found. Run `python -m crsp.fetch_daily` first."
        )
    df = pd.read_parquet(path)
    df["date"] = pd.to_datetime(df["date"])
    return df[["ticker", "date"] + COMPARE_FIELDS].rename(
        columns={c: f"{c}_crsp" for c in COMPARE_FIELDS}
    )


def _per_field_metrics(joined: pd.DataFrame) -> pd.DataFrame:
    """One row per compared field with headline diff numbers."""
    rows = []
    for f in COMPARE_FIELDS:
        m = joined[f"{f}_mass"]
        c = joined[f"{f}_crsp"]
        both = m.notna() & c.notna()
        if not both.any():
            rows.append({"field": f, "n": 0, "note": "no overlap"})
            continue

        abs_err = (m[both] - c[both]).abs()
        rel_err = abs_err / c[both].abs().replace(0, np.nan)
        rows.append(
            {
                "field": f,
                "n_matched": int(both.sum()),
                "mae": float(abs_err.mean()),
                "mae_rel": float(rel_err.mean()),
                "max_err": float(abs_err.max()),
                "max_err_rel": float(rel_err.max()),
                "corr": float(m[both].corr(c[both])),
                # Fraction of rows exceeding tolerance
                "frac_material_diff": float(
                    (
                        rel_err
                        > (PRICE_TOLERANCE if f != "volume" else VOLUME_TOLERANCE)
                    ).mean()
                ),
            }
        )
    return pd.DataFrame(rows)


def _worst_offenders(joined: pd.DataFrame, field: str, top_n: int = 10) -> pd.DataFrame:
    """The top-N largest relative disagreements for a given field."""
    m = joined[f"{field}_mass"]
    c = joined[f"{field}_crsp"]
    both = m.notna() & c.notna() & (c.abs() > 1e-9)
    if not both.any():
        return pd.DataFrame()
    diff = joined.loc[both, ["ticker", "date"]].copy()
    diff["massive"] = m[both].values
    diff["crsp"] = c[both].values
    diff["abs_err"] = (m[both] - c[both]).abs().values
    diff["rel_err"] = (diff["abs_err"] / c[both].abs()).values
    return diff.nlargest(top_n, "rel_err").reset_index(drop=True)


def _coverage_diff(massive: pd.DataFrame, crsp: pd.DataFrame) -> dict:
    """Which (ticker, date) rows exist in one but not the other?"""
    mass_keys = set(zip(massive["ticker"], massive["date"], strict=True))
    crsp_keys = set(zip(crsp["ticker"], crsp["date"], strict=True))
    only_mass = mass_keys - crsp_keys
    only_crsp = crsp_keys - mass_keys
    return {
        "n_massive_only": len(only_mass),
        "n_crsp_only": len(only_crsp),
        "n_common": len(mass_keys & crsp_keys),
        "sample_only_mass": sorted(list(only_mass))[:5],
        "sample_only_crsp": sorted(list(only_crsp))[:5],
    }


def _write_report(
    metrics: pd.DataFrame,
    coverage: dict,
    worst: dict[str, pd.DataFrame],
    out_path: Path,
) -> None:
    lines = []
    lines.append("# CRSP vs Massive Validation Report")
    lines.append("")
    lines.append(f"Generated: {pd.Timestamp.now():%Y-%m-%d %H:%M:%S}")
    lines.append("")
    lines.append("## 1. Coverage")
    lines.append("")
    lines.append(f"- Rows in both:            **{coverage['n_common']:,}**")
    lines.append(f"- Rows in Massive only:    {coverage['n_massive_only']:,}")
    lines.append(f"- Rows in CRSP only:       {coverage['n_crsp_only']:,}")
    if coverage["sample_only_mass"]:
        lines.append("")
        lines.append("Sample (ticker, date) in Massive but not CRSP:")
        for t, d in coverage["sample_only_mass"]:
            lines.append(f"  - {t}, {pd.Timestamp(d).date()}")
    if coverage["sample_only_crsp"]:
        lines.append("")
        lines.append("Sample (ticker, date) in CRSP but not Massive:")
        for t, d in coverage["sample_only_crsp"]:
            lines.append(f"  - {t}, {pd.Timestamp(d).date()}")
    lines.append("")
    lines.append("## 2. Per-field diff on the intersection")
    lines.append("")
    lines.append(metrics.to_markdown(index=False, floatfmt=".4f"))
    lines.append("")
    lines.append("## 3. Worst offenders per field")
    for field, df in worst.items():
        lines.append("")
        lines.append(f"### {field}")
        lines.append("")
        if df.empty:
            lines.append("No comparable rows.")
        else:
            lines.append(
                df.assign(
                    date=df["date"].dt.date,
                ).to_markdown(index=False, floatfmt=".4f")
            )
    lines.append("")
    lines.append("## 4. Reading this report")
    lines.append("")
    lines.append(
        "- Look at `mae_rel` column: if a field's mean relative error is > 0.5%, "
        "Massive and CRSP genuinely disagree at scale — the field is unreliable."
    )
    lines.append(
        "- `frac_material_diff` is the share of rows exceeding the tolerance. "
        "Anything > 5% is worth escalating."
    )
    lines.append(
        "- Coverage differences: rows in one source but not the other usually "
        "mean ticker resolution issues (symbol reuse, class shares, ADR quirks)."
    )
    lines.append(
        "- Worst-offender tables help you find WHICH tickers cause the diffs — "
        "cluster on issuer name to spot patterns (e.g. all financials, all ADRs)."
    )
    out_path.write_text("\n".join(lines))
    print(f"[report] wrote {out_path}")


def main() -> None:
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)

    print("[compare] loading Massive panel...")
    massive = _load_massive()
    print(f"[compare]   {len(massive):,} rows, "
          f"{massive['ticker'].nunique()} tickers")

    print("[compare] loading CRSP panel...")
    crsp = _load_crsp()
    print(f"[compare]   {len(crsp):,} rows, "
          f"{crsp['ticker'].nunique()} tickers")

    print("[compare] computing coverage overlap...")
    coverage = _coverage_diff(massive, crsp)
    print(
        f"[compare]   common={coverage['n_common']:,}   "
        f"massive_only={coverage['n_massive_only']:,}   "
        f"crsp_only={coverage['n_crsp_only']:,}"
    )

    print("[compare] joining on (ticker, date)...")
    joined = massive.merge(crsp, on=["ticker", "date"], how="inner")
    print(f"[compare]   joined rows: {len(joined):,}")
    if joined.empty:
        raise SystemExit(
            "No overlapping (ticker, date) rows. Check that CRSP was pulled "
            "for the same window and that ticker forms match "
            "(dots vs no-dots for class shares)."
        )

    print("[compare] per-field metrics...")
    metrics = _per_field_metrics(joined)
    print("\n=== Per-field diff ===")
    print(metrics.to_string(index=False, float_format=lambda x: f"{x:.4f}"))

    print("\n[compare] finding worst offenders per field...")
    worst = {f: _worst_offenders(joined, f, top_n=10) for f in COMPARE_FIELDS}
    for f, df in worst.items():
        print(f"\n--- worst 5 disagreements in {f} ---")
        if df.empty:
            print("  (none)")
        else:
            preview = df.head(5).assign(date=df["date"].dt.date.head(5))
            print(preview.to_string(index=False, float_format=lambda x: f"{x:.4f}"))

    # Persist long-format diff table for follow-up drill-down
    long_diff_rows = []
    for f in COMPARE_FIELDS:
        m = joined[f"{f}_mass"]
        c = joined[f"{f}_crsp"]
        both = m.notna() & c.notna() & (c.abs() > 1e-9)
        sub = joined.loc[both, ["ticker", "date"]].copy()
        sub["field"] = f
        sub["massive"] = m[both].values
        sub["crsp"] = c[both].values
        sub["abs_err"] = (m[both] - c[both]).abs().values
        sub["rel_err"] = (sub["abs_err"] / c[both].abs()).values
        long_diff_rows.append(sub)
    long_diff = pd.concat(long_diff_rows, ignore_index=True)
    out_parquet = CRSP_DIR / "comparison.parquet"
    long_diff.to_parquet(out_parquet, index=False)
    print(f"\n[compare] wrote {out_parquet}  ({len(long_diff):,} rows)")

    _write_report(metrics, coverage, worst, REPORTS_DIR / "crsp_validation_report.md")


if __name__ == "__main__":
    main()
