# Bond Data + "Do Bonds Lead Stocks?" Report

Generated: 2026-08-09 08:02:54

## The hypothesis

> Bond traders tend to get information earlier than stock traders.

Rationale: corporate bond investors — dominated by institutions with better credit-research resources than retail equity investors — should react to fundamental news FIRST, and equity prices should follow. If true, we should see:

    Corr(bond_return_t, stock_return_{t+1}) > Corr(stock_return_t, bond_return_{t+1})

## Data

- Bond issuers with monthly return data: **398** (from `wrdsapps_bondret.bondret`, WRDS pre-computed from cleaned TRACE trades — Dickerson, Julliard, Todorov (2023) methodology).
- Stock ↔ bond link: `wrdsapps_link_crsp_bond.bondcrsp_link` (WRDS-official mapping, no manual name-matching required).
- Rows in merged monthly panel: **3,567**
- Issuers with ≥6 months of overlap (test sample): **396**

## Results — per-issuer correlations, averaged

| Test | Mean ρ | Median ρ | Pooled ρ |
|---|---:|---:|---:|
| Contemporaneous | +0.4362 | +0.4922 | +0.3675 |
| **Bond → Stock** (bonds lead) | -0.2594 | -0.3018 | -0.2128 |
| Stock → Bond (stocks lead) | -0.0379 | -0.0227 | -0.0275 |

## Verdict

**Does not support the hypothesis in this window** — stocks appear to lead bonds by +0.185. Possible reasons: (a) this 2-year window is dominated by macro shocks that hit both markets simultaneously; (b) monthly frequency is too coarse to see intraday informational leadership; (c) large-cap S&P 500 stocks are highly liquid and information-efficient, so the equity market may price in fundamentals as fast as the bond market.

## Caveats

- **Monthly frequency dilutes any lead-lag**. The original bond-leads-stock findings (Kwan 1996) used daily returns. At monthly granularity, any 1-3 day lead by bonds gets averaged out.
- **S&P 500 is a hostile sample for this hypothesis**. Large-cap US equities are among the most liquid and information-efficient markets on Earth; bond informational leadership is more likely in mid-cap / distressed names.
- **Selection**: we only test issuers that both (a) are in the historical S&P 500 and (b) have ≥1 corporate bond outstanding with clean TRACE data. That's ~half the S&P 500, biased toward larger firms with deep debt-capital-markets presence.
- **Return definition matters**: `bondret` uses month-end price changes; stock returns are calendar-month resampled from adjusted daily closes. The month-end alignment is imperfect — bonds trade less frequently, so bondret's month-end might use a stale price.

## How this fits the wider project

The 3 raw data files in `data/bonds/` are the ingredients for any future bond-based signal:

1. **Credit spread widening as a distress signal** — combine bond yield changes with equity momentum to filter out names where the credit market is flashing red.
2. **Post-earnings drift with bond confirmation** — take equity picks that had a positive earnings surprise AND positive bond return; the joint signal is typically more reliable.
3. **Cross-asset momentum** — Fang, Kong, Wu (2018) show a factor that trades equities based on their issuers' bond return. Data is now here to reproduce that.