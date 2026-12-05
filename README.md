# AlphaLoop

**A Leakage-Proof Quant Trading System in C++**

![C++](https://img.shields.io/badge/C++-17-00599C?logo=cplusplus&logoColor=white)
![Python](https://img.shields.io/badge/Python-3776AB?logo=python&logoColor=white)
![PostgreSQL](https://img.shields.io/badge/PostgreSQL-4169E1?logo=postgresql&logoColor=white)
![Redis](https://img.shields.io/badge/Redis-DC382D?logo=redis&logoColor=white)
![Docker](https://img.shields.io/badge/Docker-2496ED?logo=docker&logoColor=white)

AlphaLoop takes an equity strategy from raw market data to live orders in one closed loop:
**ingest → clean → split → signal → backtest → execute → audit**.
Every stage is built so that future data cannot leak into past decisions.

## Highlights

- **Leakage-proof by design** — the out-of-sample slice sits behind an explicit lock (`acknowledge_lock=True`); strategy parameters are tuned on in-sample data only.
- **Verified data** — S&P 500 daily bars cross-checked against CRSP (WRDS), with a point-in-time survivorship-bias audit of the trading universe.
- **Idempotent execution** — the rebalance planner runs dry by default and records every order in a PostgreSQL audit trail; replaying a run resubmits only failed orders and never double-fills partial fills.
- **Rate-limited ingestion** — a Redis token bucket (atomic Lua script) shares a 200 req/min API budget across workers; 1.69M bars upserted in chunked, idempotent batches.
- **One-command deployment** — Flask API, PostgreSQL and Redis run together via Docker Compose.

## Architecture

```mermaid
flowchart TB
    DATA["Market data<br/>Massive · Alpaca · CRSP"]
    ING["Ingestion<br/>Redis token-bucket limiter"]
    PREP["Clean &amp; split<br/>locked in-sample / out-of-sample"]
    SIG["Strategy<br/>risk-adjusted momentum"]
    BT["Backtest<br/>cost-aware NAV engine"]
    EXE["Execution<br/>order planner · dry-run default"]
    PG[("PostgreSQL<br/>orders audit trail")]
    BRK["Alpaca<br/>paper account"]

    DATA --> ING --> PREP --> SIG
    SIG --> BT
    SIG --> EXE
    EXE --> PG
    EXE --> BRK
```

## Results

| Metric | Strategy | Equal-weight benchmark |
|---|---:|---:|
| Annualized return | **34.3%** | 17.7% |
| Sharpe ratio | **1.82** | — |
| Transaction costs | 5 bps / side | — |

<sub>Out-of-sample, Dec 2025 – Jun 2026 · S&P 500 universe · monthly rebalance · 6-1 risk-adjusted momentum, top 20%, equal weight.</sub>

## Tech Stack

**Languages:** C++17 · Python  **Data:** pandas · NumPy · PyArrow  **Services:** Flask · PostgreSQL · SQLAlchemy · Redis
**Infrastructure:** Docker Compose  **Market data & brokerage:** Massive · Alpaca · WRDS / CRSP

## Quick Start

```bash
pip install -r requirements.txt
cp .env.example .env              # add your API keys
docker compose up --build         # API + PostgreSQL + Redis
curl localhost:8000/health        # check service and dependency status
```

To run the full research pipeline from data download to backtest, see **[docs/USAGE.md](docs/USAGE.md)**.

## Roadmap

- [ ] **C++ matching engine** — limit order book with price-time priority, benchmarked for throughput and tail latency
- [ ] **C++ backtest kernel** — exposed to Python via pybind11 for large parameter sweeps
- [ ] **Testing & CI** — pytest + GoogleTest, GitHub Actions
- [ ] **Factor attribution** — SPY benchmark and Fama-French regression
- [ ] **Scheduled trading** — automated rebalances with a running P&L log
