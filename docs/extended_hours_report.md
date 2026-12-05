# Alpaca Extended-Hours Report

Generated: 2026-08-09 07:45:24
Source:    Alpaca `StockHistoricalDataClient` (IEX feed, free tier)

## Coverage

- Total hourly bars: **1,686,418**
- Distinct tickers:  **300**
- Trading dates:     **499**

### Row counts by session

| Session | Rows | % of total |
|---|---:|---:|
| pre | 302,354 | 17.9% |
| reg | 1,045,660 | 62.0% |
| post | 338,403 | 20.1% |

### Share of total volume by session

| Session | Volume share |
|---|---:|
| pre | 1.24% |
| reg | 81.39% |
| post | 17.37% |

**Sanity check**: regular hours should carry the bulk of volume (typically 90-95% for S&P 500 names on IEX). Pre-market volume concentrates around 8:30-9:30 ET (macro releases); post-market concentrates around 4:00-4:30 ET (earnings prints).

## Derived signals

Aggregating hourly bars into daily per-session summaries, we can compute signals that daily-close data alone cannot produce.

| Signal | Definition | N valid | Mean | Std |
|---|---|---:|---:|---:|
| `overnight_gap` | (reg_open − previous_reg_close) / previous_reg_close | 149,400 | 0.06% | 1.58% |
| `post_move` | (post_close − reg_close) / reg_close | 148,466 | 0.02% | 0.82% |
| `pre_volume_frac` | pre_volume / (pre_volume + reg_volume) | 149,700 | 0.38% | 1.34% |
| `reg_return` | (reg_close − reg_open) / reg_open | 149,700 | 0.04% | 1.96% |

## Cross-correlations

- **Corr(overnight_gap, same-day reg_return)** = `-0.037` — does the overnight gap continue into the regular session, or does it fade?
- **Corr(post_move, NEXT-day reg_return)** = `-0.008` — does an after-hours move predict the next trading day?

**Interpretation guide**:

- Positive `Corr(overnight_gap, reg_return)` = overnight moves persist into the day (momentum extension). Negative = mean-reversion pattern where overnight enthusiasm/panic gets faded.
- Positive `Corr(post_move, next_reg_return)` = post-earnings drift is present in this window (a classic anomaly). Near zero = market efficiently prices in overnight news by next open.

## How this fits the wider project

The extended-hours data is not currently fed back into our momentum signal — the signal is built on daily adjusted closes from Massive. Two natural extensions this file enables:

1. **Overnight-gap filter**: drop names with abnormally large overnight gaps at rebalance date (they've already re-priced; the signal is stale).
2. **Post-earnings-drift factor**: use `post_move` on earnings days as an additional signal alongside momentum.

3. **Better fill-price assumption in backtest**: instead of market-on-close, model open-of-T+1 execution using the actual pre-market bars to see how much the current backtest overstates achievable returns.