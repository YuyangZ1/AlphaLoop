"""
Pull daily FX rates for 8 major currency pairs vs USD, plus DXY (US Dollar
Index) as a validation reference. Free data via yfinance — no API key.

Normalization
-------------
yfinance uses inconsistent quotation conventions:
    EURUSD=X  = USD per EUR   (higher = EUR strengthens vs USD)
    GBPUSD=X  = USD per GBP   (higher = GBP strengthens)
    AUDUSD=X  = USD per AUD   (higher = AUD strengthens)
    JPY=X     = JPY per USD   (higher = USD strengthens vs JPY)
    CNY=X     = CNY per USD   (higher = USD strengthens)
    CAD=X     = CAD per USD   (higher = USD strengthens)
    CHF=X     = CHF per USD   (higher = USD strengthens)
    KRW=X     = KRW per USD   (higher = USD strengthens)

We normalize everything to **USD per FCU** (foreign currency unit), so a
positive return on any series means "the foreign currency strengthened
against the dollar". This lets PC1 be interpretable as a broad
"USD-strength" factor (which will show up as negative loadings on all
currencies, since USD strengthening = FCUs weakening in this convention).

Output
------
data/currency/fx_daily.parquet
    columns: date, EUR, JPY, GBP, CNY, CAD, AUD, CHF, KRW, DXY
    key:     date
"""

from __future__ import annotations

from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
CLEAN_DIR = ROOT / "data" / "clean"
FX_DIR = ROOT / "data" / "currency"

# (yfinance_ticker, invert)  — invert=True means the pair is USDxxx and we
# want 1/price to convert to USD per FCU convention
FX_TICKERS: dict[str, tuple[str, bool]] = {
    "EUR": ("EURUSD=X", False),
    "GBP": ("GBPUSD=X", False),
    "AUD": ("AUDUSD=X", False),
    "JPY": ("JPY=X", True),
    "CNY": ("CNY=X", True),
    "CAD": ("CAD=X", True),
    "CHF": ("CHF=X", True),
    "KRW": ("KRW=X", True),
}
# DXY is a currency basket, kept separately (used as validation, not as
# an input feature to PCA — including it would trivially contaminate PC1).
DXY_TICKER = "DX-Y.NYB"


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


def _fetch_one(ticker: str, start: str, end: str) -> pd.Series:
    """yfinance download for one ticker. Returns a daily-close series."""
    import yfinance as yf

    # progress=False keeps the log clean; auto_adjust irrelevant for FX
    df = yf.download(
        ticker, start=start, end=end, progress=False, auto_adjust=False
    )
    if df.empty:
        raise SystemExit(f"yfinance returned no data for {ticker}")
    # yfinance returns MultiIndex columns for a single ticker in newer versions
    if isinstance(df.columns, pd.MultiIndex):
        close = df["Close"][ticker]
    else:
        close = df["Close"]
    close.index = pd.to_datetime(close.index)
    return close.rename(ticker)


def main() -> None:
    FX_DIR.mkdir(parents=True, exist_ok=True)
    start, end = _get_window()
    print(f"[fx] window: {start} → {end}")
    print(f"[fx] pulling {len(FX_TICKERS)} FX pairs + DXY via yfinance...")

    series: dict[str, pd.Series] = {}
    for currency, (ticker, invert) in FX_TICKERS.items():
        s = _fetch_one(ticker, start, end)
        if invert:
            s = 1.0 / s
        series[currency] = s
        print(f"  {currency:4s} ({ticker:10s}, invert={invert!s:5}) → "
              f"{len(s)} obs")

    dxy = _fetch_one(DXY_TICKER, start, end)
    series["DXY"] = dxy
    print(f"  DXY  ({DXY_TICKER}) → {len(dxy)} obs")

    df = pd.concat(series, axis=1)
    df.index.name = "date"
    df = df.sort_index()

    # Forward-fill weekends / holidays that some sources report but others don't
    df = df.ffill().dropna(how="all")
    print(f"[fx] merged panel shape: {df.shape}")

    out = FX_DIR / "fx_daily.parquet"
    df.to_parquet(out)
    print(f"[fx] wrote {out}")

    print("\nHead:")
    print(df.head().to_string(float_format=lambda x: f"{x:.4f}"))
    print("\nTail:")
    print(df.tail().to_string(float_format=lambda x: f"{x:.4f}"))


if __name__ == "__main__":
    main()
