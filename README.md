# AlphaLoop

**A Leakage-Proof Quant Trading System in C++**

> 🚧 Actively developed. Scheduled rebalancing and the C++ backtest core are
> in progress — see [Roadmap](#roadmap) for what is done and what is next.

An end-to-end pipeline for researching equity alpha strategies:
universe → data → cleaning → in-sample / out-of-sample split → strategy →
backtest with transaction costs → evaluation → paper trading.

## Status
- [x] Step 0: Define universe (S&P 500 current constituents)
- [x] Step 1: Pull historical OHLCV data via Massive API
- [x] Step 2: Clean & align data
- [x] Step 3: Split in-sample / out-of-sample
- [x] Step 4: Strategy design (in-sample only)
- [x] Step 5: Backtest with transaction costs (out-of-sample)
- [ ] Step 6: Performance evaluation — *partial: Sharpe / CAGR / MaxDD + equal-weight benchmark done; factor attribution pending*
- [x] Step 7: Alpaca paper trading
- [x] Step 8: CRSP cross-validation (via WRDS)
- [ ] Step 9: Fix survivorship bias with CRSP historical universe — *partial: historical universe built; OOS rerun blocked (see Known limitations)*
- [x] Step 10: Currency PCA analysis
- [x] Step 11: CRSP corporate events overlay
- [x] Step 12: Alpaca extended-hours (pre/after market) data
- [x] Step 13: Corporate bond returns + bonds-lead-stocks test

## Key results

| | Value |
|---|---:|
| OOS window | 2025-12-31 → 2026-06-05 (107 trading days, 7 monthly rebalances) |
| OOS Sharpe (no risk-free subtraction) | 1.82 |
| OOS annualized return | 34.3% |
| Equal-weight benchmark (same universe, same window) | 17.7% |
| Strategy | 6-1 risk-adjusted momentum, top 20%, equal weight, 2% cap, monthly; low-vol filter off |
| Transaction cost assumption | 5 bps per side |

These are historical backtest numbers on a short window — see Known limitations before reading anything into them.

## Known limitations

- **Short sample.** The full panel is 2 years (2024-06 → 2026-06); OOS is only ~107 trading days. Results are not statistically conclusive.
- **Survivorship bias is not corrected for the OOS period.** CRSP S&P 500 membership data on WRDS ends 2024-12-31, but the OOS window is 2025-12 → 2026-06, so a point-in-time survivorship-bias correction of the OOS backtest is not currently possible. The audit is in [`docs/biasfree_strategy_rerun_report.md`](docs/biasfree_strategy_rerun_report.md).
- **Execution assumption.** Rebalances fill at the same day's close (market-on-close), which is more optimistic than next-day-open fills.
- **No factor attribution yet.** Excess return vs equal-weight has not been decomposed into market / size / momentum exposure.
- **Paper trading** has been executed once (one rebalance submitted to an Alpaca paper account); there is no ongoing paper-trading track record.

## Roadmap

- [ ] C++ backtest core (pybind11) with a pandas vs NumPy vs C++ benchmark
- [ ] Unit tests (pytest) for signal construction, backtest engine, IS/OOS lock, token-bucket limiter
- [ ] CI via GitHub Actions (tests + ruff lint)
- [ ] Step 6: benchmark vs SPY + Fama-French factor regression
- [ ] Pin dependency versions / add `pyproject.toml`
- [ ] Extend the backtest window into the CRSP-covered period (e.g. 2000–2024) and redo the survivorship-bias correction point-in-time
- [ ] Scheduled paper-trading rebalances with a running P&L log

## Setup

```bash
python -m venv .venv
source .venv/bin/activate          # macOS / Linux
pip install -r requirements.txt
cp .env.example .env                # then fill in your API keys
```

## Usage

```bash
# Step 0: fetch current S&P 500 constituents
python -m universe.fetch_sp500

# Step 1: pull daily OHLCV for the universe from Massive
python -m fetcher.fetch_massive --years 2

# Step 2: clean & assemble research panel
python -m cleaning.clean
python -m scripts.inspect_clean      # QA the cleaned panel

# Step 3: split in-sample / out-of-sample (default 75 / 25)
python -m splits.split
python -m scripts.inspect_split      # confirm no leakage

# Step 4: design strategy on IS only — risk-adjusted momentum
# (the optional low-vol filter is OFF in the reported results: --vol-filter-pct 0)
python -m strategy.run --vol-filter-pct 0
python -m scripts.inspect_positions  # QA the monthly positions

# Step 5: backtest with 5 bps/side transaction cost
python -m backtest.run                # IS backtest
python -m strategy.run --oos --vol-filter-pct 0   # build positions on OOS dates
python -m backtest.run --oos          # locked-in OOS backtest

# Step 7: Alpaca paper trading
python -m paper_trading.run           # dry-run (default, safe)
python -m paper_trading.run --execute # actually send orders to paper account

# Step 8: CRSP cross-validation (requires WRDS credentials on first run)
python -m crsp.fetch_daily            # pull CRSP daily for our tickers + window
python -m crsp.compare_to_massive     # writes docs/crsp_validation_report.md

# Step 9: Fix survivorship bias
python -m crsp.fetch_delisting        # pull historical S&P 500 + delisting info
python -m crsp.build_universe         # merge + emit panel_long_biasfree.parquet
python analysis/biasfree_rerun/audit_and_reproduce.py  # point-in-time audit, writes docs/biasfree_strategy_rerun_report.md

# Step 10: Currency PCA — which FX pair is the dominant factor?
python -m currency.fetch_fx           # pull 8 FX pairs + DXY via yfinance
python -m currency.pca_analysis       # PCA + writes docs/currency_pca_report.md

# Step 11: CRSP corporate events (dividends, splits, spin-offs) + strategy overlay
python -m crsp.fetch_events           # pull crsp.dsedist for all historical S&P 500 members
python -m crsp.events_analysis        # writes docs/crsp_events_report.md

# Step 12: Alpaca pre/after-market bars + overnight-gap / post-move signals
python -m alpaca_data.fetch_extended  # pull hourly bars via Alpaca IEX feed
python -m alpaca_data.session_analysis  # writes docs/extended_hours_report.md

# Step 13: Corporate bond data + "do bonds lead stocks?" test
python -m crsp.fetch_bonds            # pull bondcrsp_link + bondret + fisd_issue
python -m crsp.bonds_analysis         # aggregate to issuer-monthly, lagged corr, writes docs/bonds_lead_stocks_report.md
```

Outputs:
- `data/raw/{ticker}.parquet`         — one file per ticker, raw from Massive
- `data/clean/panel_long.parquet`     — long format research panel
- `data/clean/close_wide.parquet`     — wide format (dates × tickers, close prices)
- `data/clean/split.json`             — IS / OOS boundary metadata
- `data/clean/panel_long_is.parquet`  — IS slice (long)
- `data/clean/panel_long_oos.parquet` — OOS slice (long, locked)
- `data/clean/close_wide_is.parquet`  — IS slice (wide close)
- `data/clean/close_wide_oos.parquet` — OOS slice (wide close, locked)

Downstream strategy code should load via `splits.loader.load_in_sample()`.
Only the final backtest step should call `load_out_of_sample(acknowledge_lock=True)`.

## Service layer (Flask + Postgres + Redis + Docker)

The CLI pipeline above writes Parquet, which is great for analytical scans
but not for serving. The `api/` service exposes the pipeline over HTTP,
backed by indexed Postgres (point lookups + concurrent writes) and Redis
(a shared rate-limit budget).

```bash
# Bring up app + postgres + redis
docker compose up --build

# Liveness + dependency status
curl localhost:8000/health

# Persist ingested bars into Postgres (add ?live=true to pull fresh first)
curl -X POST localhost:8000/ingest

# Plan a rebalance (dry-run by default — nothing is submitted); returns a run_id
curl -X POST "localhost:8000/rebalance?dry_run=true"

# Read the audit trail for that run
curl "localhost:8000/audit?run_id=<run_id>"
```

Pieces:
- `db/`        — SQLAlchemy engine + `bars` / `positions` / `orders_audit`
                 tables (UPSERT writers keyed on primary key = idempotent).
- `ratelimit/` — Redis token-bucket limiter (atomic Lua refill+check+spend,
                 shared across workers, 200 req/min); falls back to an
                 in-process bucket if Redis is down. (`QuoteCache`, a TTL
                 quote cache, is implemented but not yet wired in.)
- `api/app.py` — Flask app; `/rebalance` reuses `paper_trading.rebalance`
                 and defaults to dry-run, writing an audit trail to Postgres.

## Architecture

```mermaid
flowchart LR
    subgraph SRC["External data sources"]
        MAS["Massive API<br/>daily OHLCV"]
        WRDS["WRDS / CRSP<br/>prices, membership,<br/>events, bonds"]
        ALPD["Alpaca market data<br/>extended-hours bars"]
        YF["yfinance<br/>FX pairs"]
    end

    subgraph RES["Research pipeline (CLI, Parquet)"]
        direction TB
        UNI["universe/<br/>S&P 500 constituents"] --> FET["fetcher/<br/>raw bars"]
        FET --> CLN["cleaning/<br/>calendar-aligned panel"]
        CLN --> SPL["splits/<br/>IS / OOS split<br/>(OOS locked)"]
        SPL --> STR["strategy/<br/>risk-adj. momentum<br/>(optional low-vol filter)"]
        STR --> BT["backtest/<br/>daily NAV, 5 bps/side"]
    end

    subgraph ANA["Validation & side studies"]
        CRSP["crsp/<br/>reconciliation, survivorship,<br/>events, bonds"]
        CUR["currency/<br/>FX PCA"]
        EXT["alpaca_data/<br/>session analysis"]
    end

    subgraph SVC["Service layer (Docker Compose)"]
        API["Flask API<br/>/ingest /rebalance<br/>/audit /health"]
        RB["paper_trading/<br/>order planner<br/>(dry-run default)"]
        PG[("Postgres<br/>bars, positions,<br/>orders_audit")]
        RD[("Redis<br/>token-bucket<br/>rate limiter")]
    end

    MAS --> FET
    WRDS --> CRSP
    YF --> CUR
    ALPD --> EXT
    CLN --> CRSP
    STR -- "target weights" --> RB
    API --> RB
    API -- "idempotent upserts" --> PG
    EXT -. "rate-limited pulls" .-> RD
    API --> EXT
    RB -- "orders" --> BROKER["Alpaca<br/>paper account"]
    BT --> DOCS["docs/*.md<br/>reports"]
    CRSP --> DOCS
    CUR --> DOCS
    EXT --> DOCS
```

## Project layout

```
alphaloop/
├── universe/        # universe definition (S&P 500)
├── fetcher/         # Massive API client
├── cleaning/        # raw → clean panel pipeline
├── splits/          # IS / OOS split + disciplined loader
├── strategy/        # signal, portfolio construction, IS/OOS driver
├── backtest/        # NAV engine + metrics + IS/OOS backtest driver
├── crsp/            # WRDS/CRSP fetchers + Massive-vs-CRSP validation
├── docs/            # Massive schema doc, validation reports
├── data/raw/        # raw Massive downloads (gitignored)
├── data/clean/      # cleaned panel + IS/OOS slices (gitignored)
├── data/crsp/       # CRSP pulls + diff table (gitignored)
├── data/strategy/   # strategy outputs (positions, etc.)
└── scripts/         # one-off inspection scripts
```
