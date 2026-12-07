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
# (the optional low-vol filter is OFF in the reported results: --vol-filter-pct 0)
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
python -m scripts.attribution --export    # also writes site/data/attribution.json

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

## Data validation & side studies

```bash
# CRSP cross-validation (requires WRDS credentials on first run)
python -m crsp.fetch_daily            # pull CRSP daily for our tickers + window
python -m crsp.compare_to_massive     # writes docs/crsp_validation_report.md

# Survivorship-bias audit
python -m crsp.fetch_delisting        # pull historical S&P 500 + delisting info
python -m crsp.build_universe         # merge + emit panel_long_biasfree.parquet
python analysis/biasfree_rerun/audit_and_reproduce.py  # writes docs/biasfree_strategy_rerun_report.md

# Currency PCA
python -m currency.fetch_fx           # pull 8 FX pairs + DXY via yfinance
python -m currency.pca_analysis       # writes docs/currency_pca_report.md

# CRSP corporate events (dividends, splits, spin-offs) + strategy overlay
python -m crsp.fetch_events
python -m crsp.events_analysis        # writes docs/crsp_events_report.md

# Alpaca pre/after-market bars + overnight-gap / post-move signals
python -m alpaca_data.fetch_extended
python -m alpaca_data.session_analysis  # writes docs/extended_hours_report.md

# Corporate bonds + "do bonds lead stocks?" test
python -m crsp.fetch_bonds
python -m crsp.bonds_analysis         # writes docs/bonds_lead_stocks_report.md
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
crsp/ currency/ alpaca_data/   validation & side studies
docs/           reports
```
