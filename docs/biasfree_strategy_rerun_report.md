# Bias-Free Strategy Rerun Report

## 1. Executive conclusion

The bias-free panel did **not** pass the point-in-time audit for a rigorous OOS strategy rerun.

The main blocker is that the CRSP S&P 500 membership table in the repository ends at **2024-12-31**, while the OOS strategy evaluation runs from **2025-12-31** to **2026-06-05**. Any OOS eligibility screen after 2024-12-31 would require carrying forward stale membership or using a later/current universe snapshot, neither of which is a valid point-in-time survivorship-bias correction.

No bias-free OOS performance metrics were generated, because doing so would create a misleading appearance of analytical validation.

## 2. Original-result reproduction

| Metric | Value |
|---|---:|
| Evaluation period | 2025-12-31 to 2026-06-05 |
| Return days | 107 |
| Rebalances | 7 |
| Positions per rebalance | 93 to 93 |
| Annualized return | 34.27% |
| Annualized volatility | 18.79% |
| Sharpe, no risk-free subtraction | 1.8237 |
| CAGR | 38.41% |
| Maximum drawdown | -8.57% |
| Hit rate | 57.94% |
| Equal-weight benchmark annualized return | 17.68% |
| Annualized excess return vs EW benchmark | 16.60% |
| Modeled transaction costs | 0.002268 |

This reproduces the previously reported OOS result from the saved original pipeline outputs.

## 3. Point-in-time panel audit

| Check | Result |
|---|---:|
| Bias-free panel rows | 242,551 |
| Trading dates | 500 |
| Stable securities | 540 |
| Ticker labels | 540 |
| PERMNOs | 538 |
| Rows without PERMNO | 1,000 |
| Historical S&P 500 PERMNOs | 515 |
| True delisted members | 3 |
| True delisted panel rows | 270 |
| Membership data start | 1925-12-31 |
| Membership data end | 2024-12-31 |
| Rows before membership start | 798 |
| Rows after recorded S&P 500 end | 158,122 |
| Rows after true delisting date | 0 |
| Rows after CRSP membership cutoff | 165,648 |
| Duplicate `(ticker,date)` rows | 0 |
| Duplicate `(stable_id,date)` rows | 0 |
| Ticker/dates with multiple PERMNOs | 0 |
| PERMNO/dates with multiple tickers | 0 |
| Missing closes | 19 |
| Nonpositive closes | 0 |
| Stable IDs with stale close run >30 | 0 |
| Max stale close run | 2 |

Interpretation:

- The panel is **bias-free-like** in that it contains CRSP historical members and delisting flags.
- It is **not a fully point-in-time eligible panel** because rows are not restricted to each security's actual S&P 500 membership dates.
- More importantly, the membership source is stale after 2024-12-31, while every OOS rebalance is after that date.

## 4. Corrections made

No strategy-input corrections were applied because the missing post-2024 membership data cannot be reconstructed from existing repository files without introducing assumptions. The audit and original reproduction outputs were written under separate bias-free paths.

## 5. Frozen-parameter rerun methodology

The intended rerun would have used the saved parameters exactly: 6-month lookback, 1-month skip, `top_pct=0.20`, `vol_filter_pct=0.0`, `max_weight=0.02`, `min_universe_size=50`, monthly long-only equal-weight portfolios, and 5 bps per side transaction costs. The rerun was blocked before performance generation.

## 6. Original versus bias-free performance table

Not produced. The bias-free OOS metrics are intentionally absent because the panel failed the point-in-time audit.

## 7. Universe and holdings comparison

Rebalance coverage summary:

| Sample | Rebalance dates | CRSP membership known dates | Avg priced securities | Avg known eligible securities | Avg carry-forward eligible securities |
|---|---:|---:|---:|---:|---:|
| IS | 18 | 7 | 492.6 | 503.1 | 463.3 |
| OOS | 7 | 0 | 464.0 | n/a | 441.0 |

Detailed rebalance-level coverage is in `data/strategy_biasfree/universe_coverage_by_rebalance.csv`.

## 8. Explanation of performance changes

No bias-free performance change was calculated. The correct analytical conclusion is that the existing repository cannot validate whether the original 1.8237 OOS Sharpe survives a rigorous point-in-time universe correction across the 2025-2026 OOS window.

## 9. Leakage and survivorship-bias checks

Failed checks:

- CRSP S&P 500 membership data ends on 2024-12-31, before the OOS window 2025-12-05 to 2026-06-05.
- At least one OOS rebalance date has no point-in-time CRSP membership coverage.
- The bias-free panel contains 165,648 rows after the CRSP membership cutoff.
- The panel contains 158,122 rows after recorded S&P 500 membership end dates; eligibility is not enforced in the panel itself.
- The panel contains 11,706 rows without a matching CRSP historical S&P 500 membership record.

Passed or partially passed checks:

- Original OOS metrics were reproduced from saved outputs without overwriting originals.
- Duplicate `(ticker,date)` and `(stable_id,date)` observations were checked.
- Missing and nonpositive adjusted closes were checked.
- Known true delistings were identified, but OOS membership after CRSP cutoff remains unavailable.

## 10. Short-window robustness limitations

The original OOS result is based on only 107 return days. Even if a valid point-in-time universe were available, this is a short evaluation window and should not be described with statistical certainty.

## 11. Supported claims

| Claim | Quantified result | Definition | Evaluation period | Benchmark | Simulation/live status | Supporting file | Confidence |
|---|---|---|---|---|---|---|---|
| Reproduced original OOS momentum backtest | Sharpe 1.8237; annualized return 34.27%; annualized excess 16.60 pp | Sharpe = annualized mean daily return / annualized volatility, no risk-free subtraction | 2025-12-31 to 2026-06-05 | Equal-weight benchmark over original current-member close panel | Historical backtest/simulation | `data/strategy_biasfree/original_reproduction_metrics.csv` | High |
| Audited bias-free panel for point-in-time validity | Found membership cutoff at 2024-12-31 versus OOS ending 2026-06-05 | Compared panel dates, PERMNOs, membership dates, delisting dates, duplicates, missing closes | Full panel 2024-06-07 to 2026-06-05 | N/A | Data audit, not performance | `data/strategy_biasfree/panel_audit.csv` | High |

## 12. Claims not supported by this analysis

- Do not claim the original OOS Sharpe remains valid after a rigorous point-in-time survivorship-bias correction.
- Do not claim bias-free OOS performance metrics from this repository.
- Do not claim live trading, production performance, or real-money returns.
- Do not claim the OOS universe was fully survivorship-bias-aware through 2026 without updated CRSP membership data.

## 13. Exact files supporting every claim

- `data/strategy_biasfree/panel_audit.csv`
- `data/strategy_biasfree/universe_coverage_by_rebalance.csv`
- `data/strategy_biasfree/original_reproduction_metrics.csv`
- `docs/biasfree_strategy_rerun_report.md`
- `data/strategy/backtest_oos.parquet`
- `data/strategy/positions_oos.parquet`
- `data/clean/split.json`
- `data/crsp/sp500_history.parquet`
- `data/clean/panel_long_biasfree.parquet`