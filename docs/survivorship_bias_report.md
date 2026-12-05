# Survivorship Bias Report

Generated: 2026-08-08 08:02:04
Window:    2024-06-07 → 2026-06-05

## Headline

- **3** tickers were in the S&P 500 at some point during the window but had DELISTED by end.
- That is **0.6%** of the historical universe — the exact fraction that the old "current-membership" universe was hiding.
- **12** tickers left the index in-window (not necessarily delisted; could be merged into another index member).
- **503** are still in the S&P 500 today.

## Delisting-reason breakdown

- **active**: 512
- **merger_or_acquisition**: 3

## What changed

- `data/clean/panel_long_biasfree.parquet` is the new master panel.
  Same schema as `panel_long.parquet` plus `permno`, `is_delisted`, `delisting_date`, `delisting_bucket`, `is_ever_in_sp500`, `is_current_sp500`.
- `universe/sp500_constituents_biasfree.csv` replaces the Wikipedia-current CSV as the source of truth for who was ever in the index.

## Next steps

1. Re-run the OOS backtest on the biasfree panel and compare to the biased run — the drop (if any) is the survivorship bias.
2. **Blocked for now**: CRSP S&P 500 membership ends 2024-12-31, before the OOS window, so OOS eligibility cannot be checked point-in-time. See `docs/biasfree_strategy_rerun_report.md`.
3. Unblock by extending the window back into the CRSP-covered period (e.g. 2000–2024) or sourcing post-2024 index membership.