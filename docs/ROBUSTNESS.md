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
