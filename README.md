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

<p>
  <a href="https://youtu.be/_Utw-cyH9Bs"><img src="https://img.youtube.com/vi/_Utw-cyH9Bs/maxresdefault.jpg" width="640" alt="AlphaLoop in one minute (video)"></a>
  <br>
  <sub>▶ AlphaLoop in one minute: click to watch on YouTube</sub>
</p>

AlphaLoop takes an equity strategy from raw market data to live orders in one closed loop:
**ingest → clean → split → signal → backtest → execute → audit**.
Test data stays locked in code until the final test, and every signal is tested for look-ahead.

<p align="center">
  <a href="https://yuyangz1.github.io/AlphaLoop/#orderbook"><img src="docs/demo.gif" alt="The C++ order book running in the browser: a limit order sweeps the best ask, a resting order appears on the ladder, a market order hits the bids, simulated traders move the book, and a speed test compares the std::map baseline with the optimized engine" width="100%"></a>
  <br>
  <sub>The C++ matching engine compiled to WebAssembly, running on the <a href="https://yuyangz1.github.io/AlphaLoop/">live site</a>. Every fill comes from the same code as the native build.</sub>
</p>

<table>
<tr>
<td align="center" width="33%"><h3>47M ops/s</h3>C++ matching engine</td>
<td align="center" width="33%"><h3>125 ns</h3>p99.9 latency</td>
<td align="center" width="33%"><h3>11.1B</h3>NASDAQ messages replayed</td>
</tr>
<tr>
<td align="center" width="33%"><h3>270×</h3>faster backtest kernel</td>
<td align="center" width="33%"><h3>3.3×</h3>on 4 cores</td>
<td align="center" width="33%"><h3>600+ tests</h3>7 CI checks</td>
</tr>
</table>

## What's inside

- **C++ matching engine** — price-time priority, no heap allocation on the hot path, 4.1× a `std::map` baseline · [benchmarks](docs/cpp/BENCHMARKS.md)
- **Real exchange data** — 20 NASDAQ ITCH days rebuilt order by order; 99.6%+ of executions hit the first order in the queue · [results](docs/RESULTS.md#twenty-nasdaq-days)
- **C++ backtest kernel** — called from Python through pybind11, identical to the pandas reference · [ablation](docs/cpp/BENCHMARKS.md#where-the-speed-up-comes-from-the-ablation)
- **Leakage-proof research** — out-of-sample data locked in code; momentum exposure confirmed at t = 10.0; live code matches the backtest in 6 of 6 portfolios · [results](docs/RESULTS.md#strategy-research)
- **Live loop** — scheduled paper trading on Alpaca after every close, with a daily watchdog · [paper trading](docs/PAPER_TRADING.md)
- **Production-grade** — Flask, PostgreSQL, Redis in Docker; GCC and Clang, sanitizers, ruff and mypy in CI · [testing](docs/TESTING.md)

All figures and how they were measured: [docs/RESULTS.md](docs/RESULTS.md). Design decisions: [docs/DESIGN.md](docs/DESIGN.md).

## Architecture

<p align="center">
  <img src="docs/architecture.svg" alt="AlphaLoop architecture: data, leakage-proof research, execution, and NASDAQ order books rebuilt in C++" width="100%">
</p>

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

## Roadmap

- [x] **C++ core** — matching engine and pybind11 backtest kernel
- [x] **Tested and published** — CI/CD and a live showcase site
- [x] **Beyond the backtest** — factor attribution and scheduled paper trading
- [x] **Real exchange data** — a full NASDAQ ITCH day, replayed and audited
- [x] **Exchange data at scale** — 20 NASDAQ days, Linux x86-64 servers, several cores
- [x] **Evaluation tools** — bootstrap intervals, deflated Sharpe, cost sensitivity

## License

Copyright © 2026 Yuyang Zhou. All rights reserved.

This code is published for reading and evaluation only; it is not open source. Copying, modifying, redistributing or reusing it, or presenting any part of it as your own work, requires written permission. See [LICENSE](LICENSE).
