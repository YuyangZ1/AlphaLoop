# Factor Attribution

What the strategy's returns are made of: a comparison with SPY, and a
regression of its daily returns on the Fama-French factors. The results are
on the site (section 02, "Attribution") and in the README.

```bash
python -m scripts.attribution --fetch     # download factors and SPY, print the report
python -m scripts.attribution             # report from the cached inputs
python -m scripts.attribution --export    # also write site/data/attribution.json
```

## Layout

```
attribution/factors.py      parser for the French Data Library's daily CSV files
attribution/regression.py   OLS with Newey-West standard errors (NumPy)
attribution/analysis.py     SPY comparison, factor models, decomposition
scripts/attribution.py      fetch, report, export with a content check
tests/test_attribution.py   unit tests and one real-data test
data/factors/, data/benchmark/   downloaded inputs (not committed)
```

## Inputs

| Input | Source | Notes |
|---|---|---|
| Strategy returns | `data/strategy/backtest_{is,oos}.parquet` | The frozen backtests; daily return implied by the NAV |
| Factors | Kenneth R. French Data Library: 5 factors (2x3), daily; momentum, daily | Percent in the files, converted to decimals. Vintage 202609 (built from CRSP through September 2026) |
| SPY | Massive daily closes and cash dividends | Total return: (close + dividend on the ex-date) / previous close − 1 |

Only derived results are published: SPY as a growth-of-1 series, return and
risk figures, coefficients and t-statistics. `check_attribution_payload`
rejects anything else (A-006).

## Method

Windows. In-sample (110 return days, 2025-06-30 to 2025-12-04) and
out-of-sample (107 days, 2025-12-31 to 2026-06-05) are analysed separately,
like everywhere else in the project. The regressions are also run on both
windows stacked (217 days), for more precision; no compounded return is
computed across the gap.

Models, on daily excess returns over the T-bill rate:

| Model | Factors |
|---|---|
| CAPM | MKT |
| Fama-French 3 | MKT, SMB, HML |
| Fama-French 5 + momentum | MKT, SMB, HML, RMW, CMA, MOM |

Standard errors: Newey-West with Bartlett weights and
floor(4 (n/100)^(2/9)) lags (4 here), with the n/(n−k) small-sample
correction. This is statsmodels' `cov_type="HAC"` with `use_correction=True`.

Decomposition. With an intercept, OLS residuals average zero, so

    mean(r − RF) = alpha + Σ beta_k · mean(f_k)

holds exactly. Each term is annualized (×252) and shown as a bar on the site.

SPY comparison: total return over the same holding period, beta against SPY
(with its t-statistic), correlation, tracking error, information ratio, and
up- and down-day capture (the strategy's mean return on days SPY rose or fell,
over SPY's).

## Results

Factor vintage 202609. t-statistics in brackets.

| | Out-of-sample | In-sample | Both, pooled |
|---|---:|---:|---:|
| Return days | 107 | 110 | 217 |
| Total return, strategy | +14.80% | +10.47% | — |
| Total return, SPY (dividends reinvested) | +8.46% | +11.08% | — |
| Beta against SPY | 1.05 (13.4) | 1.06 (8.6) | — |
| Tracking error / information ratio | 11.9% / 1.19 | 8.4% / −0.10 | — |
| CAPM alpha, a year | +15.2% (0.88) | −3.3% (−0.29) | +5.8% (0.56) |
| FF3 alpha, a year | +4.7% (0.33) | −2.6% (−0.24) | +2.4% (0.24) |
| FF5 + momentum alpha, a year | −13.1% (−1.14) | +1.7% (0.16) | −4.1% (−0.47) |
| Momentum loading | 0.39 (11.2) | 0.33 (5.1) | 0.38 (12.7) |
| Market loading | 0.89 (10.8) | 0.98 (9.7) | 0.91 (13.5) |
| Investment (CMA) loading | 0.58 (4.5) | 0.66 (5.1) | 0.60 (6.6) |
| Profitability (RMW) loading | −0.10 (−1.4) | −0.38 (−4.6) | −0.19 (−3.0) |
| R², CAPM → FF5 + momentum | 0.61 → 0.83 | 0.67 → 0.78 | 0.63 → 0.80 |

Out-of-sample decomposition (FF5 + momentum), a year: excess return 30.8% =
market 13.7% + momentum 19.2% + investment 5.7% + value 2.9% +
profitability 2.0% + size 0.4% + alpha −13.1%.

Reading:
- The momentum loading is positive and significant in each window and pooled.
  The strategy holds the exposure it was designed to hold.
- Out of sample, momentum earned a high premium and accounts for most of the
  strategy's gain over SPY. Against the market alone the alpha is +15.2%;
  with the factors it is −13.1%. Neither is distinguishable from zero.
- In-sample, the momentum factor itself returned almost nothing, so it
  contributed little; the market carried the return.
- The investment (CMA) loading is significant in both windows, and
  profitability (RMW) in-sample. These tilts come from the stocks that were
  winning, not from dividing by volatility (A-008).
- With about 110 days per window, an alpha needs to exceed roughly ±22% a
  year (in-sample) or ±23% (out-of-sample) to reach |t| = 2; ±18% for the
  stacked 217 days. The regressions identify exposures well and alpha poorly.

## Design decisions

**A-001 — Regressions in NumPy, checked against statsmodels.** OLS and the
Newey-West covariance are about 40 lines. Adding statsmodels as a dependency
for them was not worth it. The tests check the covariance against a direct
loop implementation of the formula and, when statsmodels is installed,
against it (it is not in the requirements, so CI runs the first check only).

**A-002 — Strategy returns are price returns.** Massive's `adjusted=true`
closes adjust for splits only. Checked on 2025-01-02 to 2025-01-07: SPY and
XOM closes are identical with `adjusted=true` and `adjusted=false`, and the
panel's XOM closes equal both. The docstring in `cleaning/clean.py`, which
said dividends were included, is corrected. The frozen backtests are not
rerun: SPY and the market factor include dividends, so every comparison here
leans against the strategy by about its holdings' dividend yield. The site's
footnote says so.

**A-003 — Returns from the NAV.** The engine charges a rebalance cost as
nav · (1 + gross) · (1 − cost), so its `net_return` column (gross − cost)
differs from the NAV's change by about 1e-6 on rebalance days. The
attribution uses the NAV-implied return, the series the site and
`compute_metrics` use.

**A-004 — The first day of each window is left out.** The portfolio is bought
at the first day's close, so that day's return is the entry cost alone and
carries no exposure to that day's factors. Totals for the strategy and SPY
both run from that close, so they cover the same holding period and match
the site's total return (last NAV / first NAV − 1).

**A-005 — Missing data is an error.** Every strategy day must have a factor
row and a SPY return; a missing day raises instead of being dropped. A
dividend whose ex-date is not a trading day raises. The two factor files
must come from the same vintage.

**A-006 — The export is allow-listed.** `attribution.json` may hold only the
listed keys, every number must be finite, SPY's series must start at exactly
1 and stay within (0.3, 3), R² must lie in [0, 1], and each decomposition must
add up to its excess return. The site joins it to `strategy.json` by date; a
test checks the dates and total returns agree.

**A-007 — Pooled regressions stack the windows.** The rows on either side of
the gap between the windows become neighbours, so Newey-West treats them as
adjacent days. With 4 lags and 217 rows, this affects 10 of the 858 lagged
cross products and does not change any conclusion.

**A-008 — Where the investment and profitability tilts come from.** The
strategy ranks by return over volatility, so the volatility scaling was the
first suspect. `in_sample_variants` rebuilds the in-sample portfolios with
every parameter frozen and three rankings, then runs the full model on each:

| In-sample ranking | Total return | Momentum | Investment | Profitability | Market | R² |
|---|---:|---:|---:|---:|---:|---:|
| Return over volatility (the strategy) | +10.5% | 0.33 (5.1) | 0.66 (5.1) | −0.38 (−4.6) | 0.98 | 0.78 |
| Return only | +14.0% | 0.33 (4.8) | 0.56 (4.4) | −0.37 (−3.9) | 1.15 | 0.83 |
| Low volatility only | −0.9% | 0.02 (0.3) | 0.64 (3.5) | −0.12 (−1.4) | 0.28 | 0.38 |

Ranking by return alone keeps both tilts, so they come from which stocks
were winning; momentum portfolios take on the style of recent winners. The
names held at every rebalance (shown on the site) are mostly hardware and
semiconductor-equipment, industrial, defense and materials companies. The
rebuilt strategy must reproduce the frozen in-sample backtest to 1e-12, and
return over volatility must reproduce the strategy's signal, or the export
fails. Only in-sample data is used; the out-of-sample window is not
rerun with other rankings.

**A-009 — Presentation.** Three changes after reviewing the first version
for anything that could read as inconsistent:
- "Market beta" on the site and in the README was the beta against SPY
  (1.05), while the model table's "Market" row is the loading on the
  Fama-French market factor (1.02 in CAPM, 0.89 with all six factors). The
  tile and README now say "Beta to SPY".
- The headline compared the strategy with the equal-weight benchmark only,
  which returned less than SPY out of sample. The hero and strategy tiles and
  the README results now show SPY too: 20.1% a year and Sharpe 1.46, against
  the strategy's 34.3% and 1.82 (Sharpe computed as in `compute_metrics`).
- The fourth tile showed alpha, which a quick reader could take for a loss.
  It now shows the share of daily variance the factors explain (R²), with the
  alpha and its t-statistic in the tile's note; alpha stays in the chart, the
  table and the notes.
In-sample, where the strategy trailed SPY, the notes add that the parameters
were not picked for the best in-sample result (rank 71 of 96 in the sweep).

## Verification

| Date | Check | Result |
|---|---|---|
| 2026-12-07 | Regressions against statsmodels 0.15 (`HAC`, `use_correction=True`), all six window × model pairs | Coefficients within 1e-15, standard errors within 2.5e-14 relative, R² identical; HC1 (0 lags) within 9e-16 |
| 2026-12-07 | SPY total return against yfinance's dividend-adjusted closes | In-sample 11.0752% vs 11.0767%, out-of-sample 8.4575% vs 8.4532%; largest daily difference 3.9e-5, on ex-dividend dates only |
| 2026-12-07 | Date alignment: SPY against MKT + RF over 271 shared days | Correlation 0.993 on the same day, −0.08 and −0.06 shifted by one day either way; no SPY day missing from the factor file |
| 2026-12-07 | Factor parsing, spot check | 2026-06-05 parsed as MKT −0.0275, MOM −0.031, RF 0.0001, matching the raw CSV rows |
| 2026-12-07 | Totals against the site | Out-of-sample 14.80% and in-sample 10.47%, equal to `strategy.json`; annualized out-of-sample return 34.3%, as in the README |
| 2026-12-07 | Massive's adjusted closes | Equal to unadjusted closes for SPY and XOM (A-002) |
| 2026-12-07 | Mutation run 4 ([TESTING.md](TESTING.md)) | 15/15 killed after two tests were added |
| 2026-12-07 | In-sample variants (A-008) | Rebuilt strategy reproduces the frozen in-sample NAV to 1e-12; return over volatility reproduces the signal to 1e-12 relative |
| 2026-12-07 | Deployed (PR #13; CI run 47757234969 on the PR, 47757529965 on `main`) | All five checks pass on both; deploy job succeeded at 05:38:38 after the last test job finished at 05:38:19. Live: `attribution.json` identical to the repository, section renders in both windows with no errors |
| 2026-12-07 | Review deployed (PR #14; CI run 47767362347 on the PR, 47768672451 on `main`) | All five checks pass on both; deploy job succeeded, started at 07:04:35 after the last test job finished at 07:04:31. Live: `attribution.json` identical to the repository; both windows show the variant comparison (0.66 / −0.38 against 0.56 / −0.37) and, in-sample, the sweep rank 71 of 96; no errors |
| 2026-12-26 | Factor data CRSP 202610 (to 2026-10-30), second out-of-sample window added | The French library revises its history each release, so earlier figures move slightly: out-of-sample momentum loading 0.38 (t 10.3), alpha −14.2% (t −1.2), R² 0.83; in-sample 0.30 (t 4.8), +0.4% (t 0.0), R² 0.79. SPY comparisons unchanged. Second window, to 2026-10-30: momentum loading 0.31 (t 4.0), alpha +17.6% (t 1.2) |

## Log

**2026-12-07 — Factor attribution** (branch `feat/factor-attribution`)
- `attribution/` package, `scripts/attribution.py`, 25 unit tests and 11 site-data tests.
- New site section 02, "Attribution" ([SITE.md](SITE.md), S-013, S-014).
- Found and documented that the price panel is split-adjusted only (A-002).

**2026-12-07 — Review of the presentation** (branch `feat/attribution-review`)
- In-sample variant test of the investment and profitability tilts, exported with the results (A-008).
- Beta renamed, SPY added to the headline figures, R² in place of alpha on the fourth tile, a note on the in-sample result (A-009).

**2026-12-07 — Records** (branch `docs/attribution-review-deploy`)
- The PR #14 deployment check is recorded under Verification.
