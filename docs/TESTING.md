# Testing

600+ automated tests cover the C++ engine, the Python pipeline and the site. Every pull request runs the suite in CI, and the site is published only when every job passes.

## Continuous integration

| Job | What it checks |
|---|---|
| C++ · GCC 13 | Release build with warnings as errors, unit and differential tests, benchmark smoke run |
| C++ · Clang 18 | The same with a second compiler |
| C++ · ASan + UBSan | Memory and undefined-behaviour checks; 200,000 random operations per seed |
| C++ · ThreadSanitizer | The multi-threaded replay, checked for data races |
| Python 3.11 | ruff, mypy, then pytest against PostgreSQL 16 and Redis 7, with a 78% coverage floor |
| Site · Node 22 | WebAssembly build, JavaScript tests, site build |
| Deploy | On `main` only, after the six jobs above pass |

## What the tests guarantee

| Area | Guarantee |
|---|---|
| Matching | After every random operation, trades, best prices and order counts match a simple reference model |
| No look-ahead | Changing prices after a date leaves that date's signal unchanged |
| Locked data | Out-of-sample loaders refuse to run without an explicit unlock |
| Backtest | NAV, drift and costs match a hand calculation |
| C++ kernel | Same picks and same daily NAV as the Python reference |
| NASDAQ replay | Every message lands, every book is empty at the close, and both books agree at full depth |
| Several cores | Every instrument ends identical to the single-threaded replay |
| Orders | A dry run never reaches the broker, and a replay never resends an order that executed |
| Rate limit | 16 threads at once are granted exactly the bucket's capacity |

## Mutation testing

Realistic bugs are planted one at a time, and the test suite has to fail on each one. Scores of the current suite:

| Code under test | Bugs caught |
|---|---:|
| Optimized `OrderBook` | 14/14 |
| Book storage and feed operations | 23/23 |
| ITCH decoder | 11/11 |
| Full-day replay | 15/15 |
| Queue audit | 19/19 |
| Backtest kernel | 12/12 |
| Research and execution pipeline | 13/13 |
| Scheduled paper trading | 31/31 |

## Run them

```bash
cmake -S cpp -B cpp/build -DCMAKE_BUILD_TYPE=Release && cmake --build cpp/build -j
ctest --test-dir cpp/build --output-on-failure

pip install -r requirements.txt -r requirements-dev.txt
pytest

scripts/build_wasm.sh && node --test site/tests/*.test.mjs
```

Tests that need PostgreSQL or Redis run where those services are available, and always in CI. Tests on licensed market data run where the data is present.
