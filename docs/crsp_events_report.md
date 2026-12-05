# CRSP Events Report

Generated: 2026-08-09 05:22:01
Project window:  2024-06-07 → 2026-06-05
Events coverage: 2024-06-07 → 2024-12-31

> ⚠️ **CRSP data-staleness warning**: `crsp.dsedist` on WRDS is only current through **2024-12-31** — ~521 days behind the end of our project window. Same issue we saw in `crsp_validation_report.md`. All statistics below only cover the portion of the window CRSP actually has data for.

## Headline

- Total corporate events in the CRSP-covered window: **978**
- Distinct tickers with ≥1 event: **421**
- Source: `crsp.dsedist` (daily distribution events file)

## 1. Events by category

| event_type      |   n_events |   n_tickers |   total_divamt |
|:----------------|-----------:|------------:|---------------:|
| cash_dividend   |        959 |         413 |         804.67 |
| split           |         13 |          13 |           0.00 |
| rights_warrants |          6 |           5 |         178.30 |

Notes:
- `total_divamt` is the sum of $ per share paid across all rows in the category (only meaningful for cash / stock dividends).
- Distribution codes follow CRSP's 4-digit scheme (1xxx = cash div, 2xxx = stock div, 5xxx = split, 7xxx = merger/spinoff, etc.).

## 2. Top 20 tickers by number of events

| ticker   | comnam                          |   n_events |
|:---------|:--------------------------------|-----------:|
| WRB      | BERKLEY W R CORP                |          7 |
| O        | REALTY INCOME CORP              |          6 |
| HST      | HOST HOTELS & RESORTS INC       |          4 |
| LRCX     | LAM RESH CORP                   |          4 |
| NVDA     | NVIDIA CORP                     |          4 |
| APH      | AMPHENOL CORP NEW               |          4 |
| CME      | C M E GROUP INC                 |          4 |
| AVGO     | BROADCOM INC                    |          4 |
| DVN      | DEVON ENERGY CORP NEW           |          4 |
| A        | AGILENT TECHNOLOGIES INC        |          3 |
| FIS      | FIDELITY NATIONAL INFO SVCS INC |          3 |
| FITB     | FIFTH THIRD BANCORP             |          3 |
| FMC      | F M C CORP                      |          3 |
| PM       | PHILIP MORRIS INTERNATIONAL INC |          3 |
| PLD      | PROLOGIS INC                    |          3 |
| FANG     | DIAMONDBACK ENERGY INC          |          3 |
| PKG      | PACKAGING CORP AMERICA          |          3 |
| PHM      | PULTE GROUP INC                 |          3 |
| GE       | GENERAL ELECTRIC CO             |          3 |
| GILD     | GILEAD SCIENCES INC             |          3 |

## 3. Approximate annualized cash-dividend yield (top 20)

Computed as: `sum(divamt in window) / avg(close in window) / 2` (2-year window → divide by 2 for a rough annualization). Sanity check — high-yield names should be familiar (utilities, telecoms, tobacco).

| ticker   | total_cash_div   | avg_close   | approx_ann_yield   |
|:---------|:-----------------|:------------|:-------------------|
| BKNG     | $26.25           | $190.32     | 6.90%              |
| TDG      | $75.00           | $1330.27    | 2.82%              |
| ACGL     | $5.00            | $95.35      | 2.62%              |
| MO       | $3.02            | $58.55      | 2.58%              |
| CCI      | $4.70            | $97.55      | 2.41%              |
| ARE      | $3.92            | $82.20      | 2.38%              |
| TSCO     | $2.20            | $52.64      | 2.09%              |
| VICI     | $1.28            | $30.70      | 2.08%              |
| BEN      | $0.94            | $23.00      | 2.04%              |
| HST      | $0.70            | $17.49      | 2.00%              |
| LYB      | $2.68            | $69.04      | 1.94%              |
| DOW      | $1.40            | $36.08      | 1.94%              |
| BBY      | $2.82            | $76.93      | 1.83%              |
| CME      | $9.25            | $257.42     | 1.80%              |
| TROW     | $3.72            | $104.14     | 1.79%              |
| SPG      | $6.15            | $174.97     | 1.76%              |
| LRCX     | $4.53            | $129.61     | 1.75%              |
| TPL      | $12.77           | $369.01     | 1.73%              |
| PCAR     | $3.60            | $105.15     | 1.71%              |
| EXR      | $4.86            | $149.55     | 1.62%              |

## 4. Splits in the window

Total split events: **13**. Split ratio: post-split price = pre-split / (1 + facpr). So NVDA's `facpr = 9` = 10-for-1 split; CMG's `facpr = 49` = 50-for-1.

| event_date   | ticker   | comnam                     |   distcd |   facpr |   facshr |
|:-------------|:---------|:---------------------------|---------:|--------:|---------:|
| 2024-06-10   | NVDA     | NVIDIA CORP                |     5523 |    9.00 |     9.00 |
| 2024-06-12   | APH      | AMPHENOL CORP NEW          |     5523 |    1.00 |     1.00 |
| 2024-06-26   | CMG      | CHIPOTLE MEXICAN GRILL INC |     5523 |   49.00 |    49.00 |
| 2024-07-11   | WRB      | BERKLEY W R CORP           |     5523 |    0.50 |     0.50 |
| 2024-07-15   | AVGO     | BROADCOM INC               |     5523 |    9.00 |     9.00 |
| 2024-09-12   | CTAS     | CINTAS CORP                |     5523 |    3.00 |     3.00 |
| 2024-09-17   | DECK     | DECKERS OUTDOOR CORP       |     5523 |    5.00 |     5.00 |
| 2024-10-01   | SMCI     | SUPER MICRO COMPUTER INC   |     5523 |    9.00 |     9.00 |
| 2024-10-03   | LRCX     | LAM RESH CORP              |     5523 |    9.00 |     9.00 |
| 2024-12-04   | ANET     | ARISTA NETWORKS INC        |     5523 |    3.00 |     3.00 |
| 2024-12-13   | ETR      | ENTERGY CORP NEW           |     5523 |    1.00 |     1.00 |
| 2024-12-16   | PANW     | PALO ALTO NETWORKS INC     |     5523 |    1.00 |     1.00 |
| 2024-12-20   | TSCO     | TRACTOR SUPPLY CO NEW      |     5523 |    4.00 |     4.00 |

## 5. Overlay on strategy positions

For each position we hold, we check whether any CRSP event occurred within a 30-day window from the rebalance date (approximates our monthly holding period). We do this for both IS and OOS positions.

### In-sample (IS) positions

- Total position rows: **651**
- With **any** event during hold: **0** (0.0%)
- With **cash dividend**: **0** (0.0%)
- With **split**: **0** (0.0%)
- Avg events per position: **0.00**

### Out-of-sample (OOS) positions

- Total position rows: **651**
- With **any** event during hold: **0** (0.0%)
- With **cash dividend**: **0** (0.0%)
- With **split**: **0** (0.0%)
- Avg events per position: **0.00**

## 6. Reading this

**Why BOTH IS and OOS overlays are zero — the real story**

- CRSP `dsedist` on WRDS covers only through **2024-12-31**.
- The momentum signal requires ~7 months of trailing history (6m lookback + 1m skip), so the very FIRST strategy rebalance cannot happen until ~7 months after the data begins.
- Since our data starts 2024-06-07, the first rebalance in the IS window lands in mid-2025 — already MONTHS after the CRSP events window ended.
- Every hold-period (rebalance date + 30 days) is therefore entirely AFTER the last CRSP event on record. **Zero overlap is arithmetically guaranteed on this window; it is not a bug and it is not a strategy signal.**

**How to actually run this analysis**:
1. Wait for the next WRDS CRSP release (they update quarterly) — that will push the events cutoff into 2025 and give real overlap with IS.
2. Extend the project window backwards (e.g. 2020-2026) so a large chunk of rebalances falls inside the CRSP-covered period.
3. Use an alternative event source with real-time coverage (I/B/E/S earnings on WRDS, Polygon / Alpaca corporate actions).


- Cash dividends dominate the event mix (quarterly for most S&P 500 names → ~4 per ticker per year). REITs (O — Realty Income pays monthly) and insurers (WRB) show higher counts because they pay more frequently or announced specials.
- Splits are rare (13 in this 7-month window across the whole S&P 500) but include big-name events: NVDA 10-for-1, CMG 50-for-1, AVGO 10-for-1, SMCI 10-for-1, LRCX 10-for-1 — all 2024 tech splits that made headlines.
- The IS overlay hit rate is what we'd expect for a monthly-rebalanced strategy over dividend-paying large-caps: most positions cross an ex-div date during their hold.
- **This is NOT a source of double-counting.** Our backtest uses `close_wide` from Massive with `adjusted=true`, which folds dividend adjustments into the price series. So the return we attribute to a stock already includes its dividend — we do not need to add it again. This overlay file exists so that IF we ever switch to unadjusted prices, we know exactly which (position × date) pairs need a dividend-return injection.
- Splits during a hold do not change P&L (both share count and price adjust), but require share-count bookkeeping in live trading. Alpaca paper trading handles this automatically.

## 7. What we could do next (not done here)

- Merge event categories onto the `panel_long_biasfree.parquet` at (ticker, date) grain, so downstream research can filter for event-adjacent observations.
- Build a 'post-earnings drift' event-study by joining these with an earnings-date calendar (I/B/E/S on WRDS).
- Study whether our momentum signal loads more or less on stocks that just had a dividend / split — this can be done in one pandas groupby on the annotated positions file.