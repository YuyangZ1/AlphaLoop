# AlphaLoop

**A Leakage-Proof Quant Trading System in C++**

[![CI](https://github.com/YuyangZ1/AlphaLoop/actions/workflows/ci.yml/badge.svg)](https://github.com/YuyangZ1/AlphaLoop/actions/workflows/ci.yml)
[![Paper trading](https://github.com/YuyangZ1/AlphaLoop/actions/workflows/paper.yml/badge.svg)](https://github.com/YuyangZ1/AlphaLoop/actions/workflows/paper.yml)
![C++](https://img.shields.io/badge/C++-17-00599C?logo=cplusplus&logoColor=white)
![Python](https://img.shields.io/badge/Python-3776AB?logo=python&logoColor=white)
![PostgreSQL](https://img.shields.io/badge/PostgreSQL-4169E1?logo=postgresql&logoColor=white)
![Redis](https://img.shields.io/badge/Redis-DC382D?logo=redis&logoColor=white)
![Docker](https://img.shields.io/badge/Docker-2496ED?logo=docker&logoColor=white)

<p>
  <a href="https://yuyangz1.github.io/AlphaLoop/"><img src="https://img.shields.io/badge/Live_demo-yuyangz1.github.io%2FAlphaLoop-338ced?style=for-the-badge" alt="Live demo: yuyangz1.github.io/AlphaLoop"></a>
</p>

AlphaLoop takes an equity strategy from raw market data to live orders in one closed loop:
**ingest → clean → split → signal → backtest → execute → audit**.
Every stage is built so that future data cannot leak into past decisions.

<p align="center">
  <a href="https://yuyangz1.github.io/AlphaLoop/#orderbook"><img src="docs/demo.gif" alt="The C++ order book running in the browser: a limit order sweeps the best ask, a resting order appears on the ladder, a market order hits the bids, simulated traders move the book, and a speed test compares the std::map baseline with the optimized engine" width="100%"></a>
  <br>
  <sub>The C++ matching engine compiled to WebAssembly, running on the <a href="https://yuyangz1.github.io/AlphaLoop/">live site</a>. Every fill comes from the same code as the native build.</sub>
</p>

## Highlights

- **C++ matching engine** — limit order book with price-time priority: **47M orders/s, 125 ns p99.9 latency**, 4.1× the throughput of a `std::map` baseline with no heap allocation on the hot path. Verified against a reference model over 17M randomized operations.
- **Real NASDAQ data, rebuilt** — a NASDAQ TotalView-ITCH 5.0 decoder replays every order message of 20 full trading days from 2019 to 2026 (11.1B book messages; up to 947M messages, 12,630 instruments and 5.5M resting orders in a day) through the engine's books. Every message lands, the optimized book matches the `std::map` baseline level by level on all 20 days, and it runs **3.8–5.0× faster**. The exchange reports which order each execution hit: on every day, **99.6% or more** of executions in market hours hit the first order in the rebuilt queue at the best price.
- **Runs in the browser** — the same engine compiled to WebAssembly powers an interactive order book on the [live site](https://yuyangz1.github.io/AlphaLoop/), with an in-browser speed test that reproduces the native benchmark's trades exactly.
- **C++ backtest kernel** — the signal, portfolio and daily NAV rewritten in C++ and called from Python through pybind11: **270× faster** per parameter set than the pandas reference, with identical picks on every rebalance and NAV within 1e-15. A 96-set in-sample parameter sweep runs in 20 ms.
- **Where the speed-up comes from** — a controlled ablation varies one factor at a time across pandas, vectorised numpy and C++, two window algorithms and two schedules, each checked against the reference before it is timed. The 270× splits into 1.5× from running-sum windows inside pandas, 14.6× from leaving pandas for vectorised numpy, 3.8× from computing rebalance days only, and 3.2× from C++ over numpy; against two-pass windows, running sums are 8.8–32× faster. It also exposed a cache-unfriendly memory layout, fixed with bit-identical results.
- **Factor attribution** — daily returns regressed on the Fama-French five factors plus momentum with Newey-West standard errors (NumPy, matching statsmodels to 1e-14). Out of sample the strategy beat SPY by 6.3 points, with a momentum loading of 0.39 (t = 11): the gain comes from the exposure it was built to hold.
- **Scheduled paper trading** — after every US close a GitHub Actions job runs the frozen strategy against an Alpaca paper account: at each month-end it rebuilds the portfolio from fresh bars with the research code itself (which reproduces the backtest's holdings name for name on the research data), sends the orders for the next open, and commits every order, fill and day's equity to a ledger branch. The running P&L against SPY is on the [live site](https://yuyangz1.github.io/AlphaLoop/#paper).
- **Leakage-proof by design** — the out-of-sample slice sits behind an explicit lock (`acknowledge_lock=True`); strategy parameters are tuned on in-sample data only.
- **Verified data** — S&P 500 daily bars cross-checked against CRSP (WRDS), with a point-in-time survivorship-bias audit of the trading universe.
- **Idempotent execution** — the rebalance planner runs dry by default and records every order in a PostgreSQL audit trail; replaying a run resubmits only failed orders and never double-fills partial fills.
- **Rate-limited ingestion** — a Redis token bucket (atomic Lua script) shares Alpaca's 200 req/min budget across API workers; 1.69M bars upserted in chunked, idempotent batches.
- **Continuous integration** — every pull request builds the engine with GCC and Clang (warnings as errors) and runs it under ASan/UBSan and ThreadSanitizer; pytest checks the leakage guards, backtest accounting and order replay, checks the C++ backtest kernel against the Python reference, and runs integration tests against live PostgreSQL and Redis; ruff and mypy check the Python code first.
- **One-command deployment** — Flask API, PostgreSQL and Redis run together via Docker Compose.

## Architecture

<p align="center">
  <img src="docs/architecture.svg" alt="AlphaLoop architecture: data, leakage-proof research, execution, and NASDAQ order books rebuilt in C++" width="100%">
</p>

## Results

| Metric | Strategy | Equal-weight benchmark | SPY |
|---|---:|---:|---:|
| Annualized return | **34.3%** | 17.7% | 20.1% |
| Sharpe ratio | **1.82** | 1.40 | 1.46 |
| Transaction costs | 5 bps / side | — | — |

<sub>Out-of-sample, Dec 2025 – Jun 2026 · S&P 500 universe · monthly rebalance · 6-1 risk-adjusted momentum, top 20%, equal weight · SPY with dividends reinvested, the strategy and the equal-weight benchmark without.</sub>

### Factor attribution

| | Out-of-sample | In-sample |
|---|---:|---:|
| Total return, strategy vs SPY | **+14.8%** vs +8.5% | +10.5% vs +11.1% |
| Beta to SPY | 1.05 | 1.06 |
| Momentum loading (t) | **0.39 (11.2)** | 0.33 (5.1) |
| Alpha after FF5 + momentum, a year (t) | −13.1% (−1.1) | +1.7% (0.2) |
| R², FF5 + momentum | 0.83 | 0.78 |

<sub>Daily excess returns over T-bills, 107 and 110 days · Newey-West standard errors, 4 lags · SPY with dividends reinvested, strategy price returns only · factors from the Kenneth R. French Data Library. Neither alpha is distinguishable from zero; the momentum loading is significant in both windows. Method in [docs/ATTRIBUTION.md](docs/ATTRIBUTION.md).</sub>

### Matching engine

| Implementation | Throughput | p99 | p99.9 |
|---|---:|---:|---:|
| `std::map` + `std::list` baseline | 11.5M ops/s | 542 ns | 792 ns |
| **AlphaLoop `OrderBook`** | **47.4M ops/s** | **84 ns** | **125 ns** |

<sub>2M-operation synthetic order flow (limit, market, cancel) at ~2,500 resting orders · single thread, Apple M1, Clang `-O3` · median of 5 runs. Method and per-optimization results in [docs/cpp/BENCHMARKS.md](docs/cpp/BENCHMARKS.md).</sub>

### Twenty NASDAQ days

| Check on the rebuilt books | Result |
|---|---:|
| Trading days replayed | 20, from 2019 to 2026 |
| Book messages applied (add, execute, cancel, delete, replace) | 11,079,320,637 of 11,079,320,637 |
| Optimized book vs baseline, full depth every hour | 0 differences in 3,300,266 comparisons |
| Executions in market hours that hit the first order at the best price | **99.60–99.93%** by day |
| Speed of the optimized book over the `std::map` baseline | **3.81–5.00×** by day |

One day in detail, 30 January 2019:

| Book | Time for the day | Messages/s | Add p99.9 |
|---|---:|---:|---:|
| `std::map` baseline | 142.9 s | 2.54M | 1,459 ns |
| **AlphaLoop `OrderBook`** | **31.2 s** | **11.65M** | **750 ns** |

<sub>NASDAQ TotalView-ITCH 5.0: every public day file that fits on the disk, chosen by rule before any was run ([D-023](docs/cpp/DECISIONS.md)) · books alone, with reading and decoding left out · single thread, Apple M1, Clang `-O3` · median of 3 alternating runs per book and day. The price-level window (1,024 levels per side) was sized on 30 January 2019 and kept for every day. Per-day results in [docs/cpp/BENCHMARKS.md](docs/cpp/BENCHMARKS.md#across-twenty-nasdaq-days); the audit in [docs/cpp/DECISIONS.md](docs/cpp/DECISIONS.md) (D-020 to D-023). Executions at a stated price, mostly the opening, closing and halt crosses, are counted apart. The raw feed is not redistributed.</sub>

On Linux x86-64 servers (AMD EPYC and Intel Xeon, GCC and Clang) the day replays to the same results, and the optimized book is **3.1–3.4×** faster ([details](docs/cpp/BENCHMARKS.md#on-linux-x86-64)).

Split across cores by instrument, the books replay the day **3.3× faster on 4 cores** and 4.6× on 8, and every one of its 8,695 instruments ends identical to the single-threaded replay ([details](docs/cpp/BENCHMARKS.md#on-several-cores)).

### Backtest kernel

| Implementation | Per parameter set | 96-set sweep |
|---|---:|---:|
| pandas reference | 57 ms | 5.5 s |
| vectorised numpy, same algorithm as the kernel | 0.67 ms | 64 ms |
| **AlphaLoop C++ kernel** | **0.21 ms** | **20 ms** |

| Step (one change at a time) | Faster by |
|---|---:|
| Running-sum windows, still in pandas | 1.5× |
| pandas → vectorised numpy, same algorithm | 14.6× |
| Signals on rebalance days only | 3.8× |
| numpy → C++, same algorithm | 3.2× |
| **Total** | **270×** |

<sub>Full pipeline per set (signal, monthly portfolio, daily NAV, metrics) on the in-sample panel, 375 days × 464 tickers · Apple M1, single thread · median of 9 interleaved rounds. Every variant matches the reference on all 96 sets before it is timed: no differing pick over 664 rebalances, NAV within 1e-14. The full 3-factor table, window-length scaling and a precision study are in [docs/cpp/BENCHMARKS.md](docs/cpp/BENCHMARKS.md#where-the-speed-up-comes-from-the-ablation).</sub>

## Tech Stack

| Layer | Tools |
|---|---|
| **Languages** | C++17 · Python |
| **Data** | pandas · NumPy · PyArrow |
| **Services** | Flask · PostgreSQL · SQLAlchemy · Redis |
| **Build & test** | CMake · pybind11 · GoogleTest · pytest · ruff · mypy · ASan / UBSan / TSan · GitHub Actions |
| **Infrastructure** | Docker Compose |
| **Market data & brokerage** | Massive · Alpaca · WRDS / CRSP · Kenneth R. French Data Library |

## Quick Start

```bash
pip install -r requirements.txt
cp .env.example .env              # add your API keys
docker compose up --build         # API + PostgreSQL + Redis
curl localhost:8000/health        # check service and dependency status
```

To run the full research pipeline from data download to backtest, see **[docs/USAGE.md](docs/USAGE.md)**.

Build, test and benchmark the C++ engine:

```bash
cd cpp
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release && cmake --build build -j
ctest --test-dir build                 # 200 GoogleTest cases
./build/engine_bench --impl all        # baseline vs optimized
```

Replay a NASDAQ ITCH day (the sample files are on NASDAQ's site; keep them under `data/itch/`):

```bash
./build/itch_replay data/itch/01302019.NASDAQ_ITCH50.gz   # rebuild every book, with hourly checks
./build/itch_audit  data/itch/01302019.NASDAQ_ITCH50.gz   # queue order against the exchange's trades
./build/itch_bench  data/itch/01302019.NASDAQ_ITCH50.gz   # books alone; --book map for the baseline
./build/itch_parallel data/itch/01302019.NASDAQ_ITCH50.gz --mode books --threads 4 --plan rr --verify   # books on 4 threads, checked against one
```

Run all three on every public day (from the repository root; each file is downloaded to a directory you name, outside the repository, and deleted once its day is done):

```bash
python -m scripts.itch_days --tmp /path/outside/the/repo
python -m scripts.itch_days --summary
```

Build the C++ backtest kernel as a Python module, then run the in-sample parameter sweep and the speed comparison (the last two need the local research data):

```bash
pip install -r requirements-dev.txt    # includes pybind11
scripts/build_kernel.sh                # -> backtest/_kernel*.so
python -m scripts.sweep_backtest       # in-sample Sharpe for 96 parameter sets
python -m scripts.bench_kernel         # pandas reference vs C++ kernel
python -m scripts.bench_ablation grid  # every language x algorithm x schedule, checked then timed
```

Run the factor attribution (downloads the Fama-French factors and SPY into `data/`; the Massive key comes from `.env`):

```bash
python -m scripts.attribution --fetch    # strategy vs SPY, CAPM / FF3 / FF5 + momentum
```

Run the scheduled paper trading by hand (paper account only; without `--execute` it plans the month-end orders and sends nothing; see [docs/PAPER_TRADING.md](docs/PAPER_TRADING.md)):

```bash
python -m paper_trading.daily --ledger _ledger             # dry run
python -m paper_trading.daily --ledger _ledger --execute   # what the workflow runs once enabled
```

Build the showcase site locally, including the engine compiled to WebAssembly (uses `em++`, or the pinned Emscripten Docker image; see [docs/SITE.md](docs/SITE.md)):

```bash
python -m scripts.paper_site            # paper-trading data (from _ledger if present)
scripts/build_wasm.sh && python -m scripts.build_site
python -m http.server -d _site 8000   # http://localhost:8000
```

Run the Python tests (integration tests need PostgreSQL and Redis, otherwise they are skipped; see [docs/TESTING.md](docs/TESTING.md)):

```bash
pip install -r requirements-dev.txt
pytest
```

## Roadmap

- [x] **C++ core** — matching engine and pybind11 backtest kernel
- [x] **Tested and published** — CI/CD and a live showcase site
- [x] **Beyond the backtest** — factor attribution and scheduled paper trading
- [x] **Real exchange data** — a full NASDAQ ITCH day, replayed and audited
- [x] **Exchange data at scale** — 20 NASDAQ days, Linux x86-64 servers, several cores

## License

Copyright © 2026 Yuyang Zhou. All rights reserved.

This code is published for reading and evaluation only; it is not open source. Copying, modifying, redistributing or reusing it, or presenting any part of it as your own work, requires written permission. See [LICENSE](LICENSE).
