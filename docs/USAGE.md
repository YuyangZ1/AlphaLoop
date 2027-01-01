# AlphaLoop — Full Usage Guide

Step-by-step commands for every stage of the pipeline. For an overview, see the [README](../README.md).

## Setup

```bash
python -m venv .venv
source .venv/bin/activate          # macOS / Linux
pip install -r requirements.txt
cp .env.example .env                # then fill in your API keys
```

## Research pipeline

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
python -m strategy.run --vol-filter-pct 0
python -m scripts.inspect_positions  # QA the monthly positions

# Step 5: backtest with 5 bps/side transaction cost
python -m backtest.run                # IS backtest
python -m strategy.run --oos --vol-filter-pct 0   # build positions on OOS dates
python -m backtest.run --oos          # locked-in OOS backtest

# Step 6 (optional): C++ backtest kernel and an in-sample parameter sweep
scripts/build_kernel.sh               # needs pybind11 (requirements-dev.txt)
python -m scripts.sweep_backtest      # IS Sharpe for 96 parameter sets; never loads OOS
python -m scripts.bench_kernel        # pandas reference vs C++ kernel

# Step 7 (optional): factor attribution, strategy vs SPY and Fama-French
python -m scripts.attribution --fetch     # downloads factors and SPY into data/, prints the report
python -m scripts.attribution --export    # also writes reports/attribution.json

# Step 8: Alpaca paper trading
python -m paper_trading.run           # dry-run (default, safe): latest stored backtest positions
python -m paper_trading.run --execute # actually send orders to paper account

# Scheduled paper trading (docs/PAPER_TRADING.md): targets rebuilt from fresh
# Alpaca bars at each month-end; .github/workflows/paper.yml runs it daily
python -m paper_trading.daily --ledger _ledger             # dry run
python -m paper_trading.daily --ledger _ledger --execute   # send orders
```

Downstream strategy code should load data via `splits.loader.load_in_sample()`.
Only the final backtest step may call `load_out_of_sample(acknowledge_lock=True)`.

## C++ engine, NASDAQ data, kernel, site

Run from the repository root unless a step says otherwise.

Build, test and benchmark the C++ engine:

```bash
cd cpp
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release && cmake --build build -j
ctest --test-dir build                 # GoogleTest cases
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

Run the scheduled paper trading by hand (paper account only; without `--execute` it plans the month-end orders and sends nothing; see [docs/PAPER_TRADING.md](PAPER_TRADING.md)):

```bash
python -m paper_trading.daily --ledger _ledger             # dry run
python -m paper_trading.daily --ledger _ledger --execute   # what the workflow runs once enabled
```

Build the showcase site locally, including the engine compiled to WebAssembly (uses `em++`, or the pinned Emscripten Docker image):

```bash
python -m scripts.paper_site            # paper-trading data (from _ledger if present)
scripts/build_wasm.sh && python -m scripts.build_site
python -m http.server -d _site 8000   # http://localhost:8000
```

Run the Python tests (integration tests need PostgreSQL and Redis, otherwise they are skipped; see [docs/TESTING.md](TESTING.md)):

```bash
pip install -r requirements-dev.txt
pytest
```

## Data validation & studies

```bash
# CRSP cross-validation (requires WRDS credentials on first run)
python -m crsp.fetch_daily            # pull CRSP daily for our tickers + window
python -m crsp.compare_to_massive     # writes reports/crsp_validation_report.md

# Historical S&P 500 membership
python -m crsp.fetch_delisting        # pull historical S&P 500 + delisting info
python -m crsp.build_universe         # merge + emit panel_long_biasfree.parquet

# Currency PCA
python -m currency.fetch_fx           # pull 8 FX pairs + DXY via yfinance
python -m currency.pca_analysis       # writes reports/currency_pca_report.md

# CRSP corporate events (dividends, splits, spin-offs) + strategy overlay
python -m crsp.fetch_events
python -m crsp.events_analysis        # writes reports/crsp_events_report.md

# Alpaca pre/after-market bars + overnight-gap / post-move signals
python -m alpaca_data.fetch_extended
python -m alpaca_data.session_analysis  # writes reports/extended_hours_report.md

# Corporate bonds and equity returns
python -m crsp.fetch_bonds
python -m crsp.bonds_analysis         # writes reports/bonds_lead_stocks_report.md
```

## Service layer (Flask + PostgreSQL + Redis)

```bash
docker compose up --build                              # app + postgres + redis

curl localhost:8000/health                             # liveness + dependency status
curl -X POST localhost:8000/ingest                     # persist bars (?live=true to pull fresh first)
curl -X POST "localhost:8000/rebalance?dry_run=true"   # plan a rebalance; returns a run_id
curl "localhost:8000/audit?run_id=<run_id>"            # read the audit trail for that run
```

- `db/` — SQLAlchemy engine and `bars` / `positions` / `orders_audit` tables; UPSERT writers keyed on primary key, so writes are idempotent.
- `ratelimit/` — Redis token-bucket limiter (atomic Lua refill + check + spend, shared across workers, 200 req/min); falls back to an in-process bucket if Redis is unavailable.
- `api/app.py` — Flask app; `/rebalance` reuses `paper_trading.rebalance`, defaults to dry-run, and writes an audit trail to PostgreSQL.

## Outputs

| Path | Contents |
|---|---|
| `data/raw/{ticker}.parquet` | Raw daily bars, one file per ticker |
| `data/clean/panel_long.parquet` | Long-format research panel |
| `data/clean/close_wide.parquet` | Wide close prices (dates × tickers) |
| `data/clean/split.json` | IS / OOS boundary metadata |
| `data/clean/*_is.parquet`, `*_oos.parquet` | IS and locked OOS slices |

Data files are not committed to the repository.

## Project layout

```
universe/       S&P 500 universe definition
fetcher/        market-data client
cleaning/       raw → clean panel
splits/         IS / OOS split + locked loader
strategy/       signal, portfolio construction
backtest/       NAV engine + metrics
paper_trading/  order planner + Alpaca client; scheduled daily run and ledger
api/ db/ ratelimit/   service layer
cpp/            matching engine, NASDAQ replay, backtest kernel
crsp/ currency/ alpaca_data/   data validation & studies
site/           showcase site
docs/           documentation
```
