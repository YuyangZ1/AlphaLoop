# Robustness

Checks that the strategy's results hold beyond the first out-of-sample
window. Each method is fixed before it runs.

## R-001 · Second out-of-sample window

Data that did not exist when the parameters were frozen.

| | |
|---|---|
| Window | 2026-06-08 to 2026-11-30, after the first out-of-sample window ends (2026-06-05); backtest from the first month-end, 2026-06-30 |
| Data | Massive daily bars, split-adjusted, cleaned with the research rules; kept apart in `data/forward/` |
| Universe | The 464 tickers of the research panel, so both windows are comparable |
| Strategy | Frozen parameters (`data/strategy/params_oos.json`), same engine, 5 bps per side |
| Safeguards | Loaders behind the same lock as the first window; the first window reproduced from the new download before the test; the test runs once and refuses to run again |

```bash
python -m scripts.second_oos --fetch --build --reproduce   # download, clean, check
python -m scripts.second_oos --run                         # once
```

Code: `splits/forward.py`, `scripts/second_oos.py`. Tests: `tests/test_second_oos.py`.

| | First out-of-sample | Second out-of-sample |
|---|---:|---:|
| Dates | 2025-12-31 – 2026-06-05 | 2026-06-30 – 2026-11-30 |
| Strategy | **+14.8%** | −4.4% |
| Equal-weight benchmark | +7.4% | +3.6% |
| Sharpe ratio | **1.82** | −0.45 |
| Momentum factor, Jul – Oct 2026 | | −17.0% (strategy −1.5%) |

The second window fell in a momentum drawdown. Its loss is the factor
exposure the strategy is built to hold: momentum loading 0.31 (t = 4.0),
alpha after Fama-French 5 + momentum +17.6% a year (t = 1.2), through the
factor data's last day, 2026-10-30.

## R-002 · Statistical precision

Annualised Sharpe ratios with standard errors that allow for skewness and
fat tails (Mertens 2002), the probabilistic Sharpe ratio (PSR, Bailey and
López de Prado 2012), a stationary bootstrap (10,000 resamples, mean block
5 days), and the deflated Sharpe ratio over the 96-set in-sample sweep
(Bailey and López de Prado 2014). Code: `backtest/significance.py`.

| Window | Days | Sharpe | 95% interval | Bootstrap 95% | PSR (> 0) |
|---|---:|---:|---:|---:|---:|
| In-sample | 110 | 1.66 | −1.48 – 4.79 | −0.72 – 4.54 | 85% |
| First out-of-sample | 107 | 1.82 | −1.20 – 4.84 | −0.60 – 4.20 | 88% |
| Second out-of-sample | 106 | −0.45 | −3.48 – 2.57 | −2.55 – 1.77 | 39% |
| Both out-of-sample | 213 | 0.67 | −1.47 – 2.82 | −1.07 – 2.50 | 73% |

Deflated Sharpe ratio, in-sample: the best of 96 sets would reach 0.75 by
luck alone; the chosen set's 1.66 clears it with probability 71%. The
chosen set ranked 71st of 96 in-sample, so selection adds little.

## R-003 · Transaction costs

The same positions rerun at each cost per side (`backtest/costs.py`); at
5 bps the reruns match the stored backtests day for day.

| Cost per side | In-sample | First OOS | Second OOS | Both OOS |
|---|---:|---:|---:|---:|
| 0 bps | +10.7% | +15.0% | −4.2% | +10.2% |
| **5 bps (assumed)** | **+10.5%** | **+14.8%** | **−4.4%** | **+9.8%** |
| 20 bps | +9.9% | +14.2% | −5.0% | +8.5% |
| 50 bps | +8.7% | +13.0% | −6.2% | +6.0% |
| Break-even | 275 bps | 391 bps | — | **125 bps** |

Returns are measured from the close of each window's first backtest day, as
in every other figure. Break-even across both out-of-sample windows is 25×
the cost assumed.

```bash
python -m scripts.export_site_data --only robustness   # site/data/robustness.json
```
