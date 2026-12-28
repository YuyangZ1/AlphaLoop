# Testing & Continuous Integration

What is tested in the Python pipeline, how CI runs it, and the recorded results
of verification runs. The C++ engine's own test record is in
[cpp/TESTING.md](cpp/TESTING.md).

## Continuous integration

Workflow: [`.github/workflows/ci.yml`](../.github/workflows/ci.yml). It runs on every push to
`main` and on every pull request.

| Job | Runner | What it does |
|---|---|---|
| C++ (gcc, Release) | ubuntu-24.04, GCC 13 | Build with `-Werror`, run 237 GoogleTest cases, smoke-run the benchmark |
| C++ (clang, Release) | ubuntu-24.04, Clang 18 | Same as above with Clang |
| C++ (clang, ASan + UBSan) | ubuntu-24.04, Clang 18 | Debug build with sanitizers; any report aborts the run; differential tests at 200,000 ops/seed |
| C++ (clang, ThreadSanitizer) | ubuntu-24.04, Clang 18 | Debug build with ThreadSanitizer; runs the multi-threaded replay's tests (`ItchSharded`, `ShardPlan`, `BatchQueue`); any data race fails the run |
| Python | ubuntu-24.04, Python 3.11 | `ruff check` and `mypy` (settings in `pyproject.toml`), build the C++ backtest kernel (`scripts/build_kernel.sh`, which also builds the ITCH tools the end-to-end tests run), then `pytest` with PostgreSQL 16 and Redis 7 service containers, a coverage report in the job summary and a 78% coverage floor |
| Site | ubuntu-24.04, Node 22 | Compile the order book to WebAssembly (pinned Emscripten image, `-Werror`), run the site's unit tests and the tests against the compiled module, build `paper.json` from the `paper-ledger` branch (with its content check), then a site build |
| Deploy site | ubuntu-24.04 | On `main` only (push or manual run), after the six jobs above pass: publishes the site the Site job built to GitHub Pages |

A second workflow, [`.github/workflows/paper.yml`](../.github/workflows/paper.yml),
runs the scheduled paper trading on weekdays after the US close
([PAPER_TRADING.md](PAPER_TRADING.md)). It commits its ledger to the
`paper-ledger` branch and then starts `ci.yml` on `main`, so the site picks
up the new day through the same six checks. A third,
[`.github/workflows/paper-watchdog.yml`](../.github/workflows/paper-watchdog.yml),
checks once a day that the ledger holds the latest session and fails if not,
so a missed or silent run notifies the maintainer (PAPER_TRADING.md, P-014).

Continuous deployment is the last job of the same workflow, so a commit whose
tests fail is never published. On a pull request the deploy job is skipped;
the required checks are unchanged. See [SITE.md](SITE.md), S-012.

Design notes:
- **Warnings are errors in CI only** (`-DALPHALOOP_WERROR=ON`). Local builds keep warnings non-fatal, so a new compiler version cannot block someone building the project.
- **UBSan stops at the first error** (`-fno-sanitize-recover=all`). By default UBSan prints a report and continues, so the test would still pass.
- **The benchmark smoke run fails if implementations disagree.** `engine_bench` exits with an error when the trade checksums differ. CI machines are too noisy for the timing numbers to mean anything, so only agreement is checked.
- **Integration tests cannot be skipped silently in CI.** With `ALPHALOOP_REQUIRE_SERVICES=1`, an unreachable database or Redis fails the run instead of skipping the tests.
- **Neither can the kernel tests.** Without a built kernel, `tests/test_kernel.py` skips locally; `ALPHALOOP_REQUIRE_KERNEL=1` in CI turns that into a failure.
- **Deployment waits for every test.** Until 2026-12-06 a separate Pages workflow deployed the site in parallel with CI. Branch protection already required the checks before a merge, but the deploy itself did not wait for them on `main`. It is now a job in `ci.yml` that needs all of them.
- **Runs on `main` are never cancelled.** A new push to a pull request cancels that pull request's older run; on `main`, each merge's run finishes, so each is tested and deployed in order.
- **Python code checks (2026-12-24).** `ruff` runs pyflakes, the pycodestyle errors that are not about layout and flake8-bugbear; `mypy` checks the project's own Python packages and scripts (tests excluded: running them checks them). Both run before the tests, in the same required job. The tools are pinned in `requirements-dev.txt`, so a new release's rules cannot turn a passing commit red. Layout is not enforced: reformatting would rewrite most files for no change in behaviour. Coverage is reported for the packages the tests are meant to cover (`[tool.coverage.run]`); one-off research and download scripts are left out. Below 78% the job fails (`--cov-fail-under` in `ci.yml`, not in `pyproject.toml`: CI runs the database and Redis tests, a local run without the services covers less and should not fail for it).
- **ThreadSanitizer in its own job (2026-12-25).** It cannot share a build with ASan, so the multi-threaded replay (D-025 in [cpp/DECISIONS.md](cpp/DECISIONS.md)) gets a separate Debug build that runs only its tests; `halt_on_error=1` turns any report into a failure. Ubuntu 24.04 randomizes more address bits than ThreadSanitizer supports, so the job first sets `vm.mmap_rnd_bits=28`. The deploy job waits for it as for the others.
- **Actions on Node.js 24 (2026-12-23).** GitHub is retiring Node.js 20 for actions, and every run warned about it. All workflows now use the current major versions: `checkout` v7, `setup-python` v7, `setup-node` v7, `upload-artifact` v7, `upload-pages-artifact` v5, `deploy-pages` v5. Read before the change: no input used here was removed; `checkout` keeps the token for `git push` in a separate file, which covers worktrees since v6.0.1, so `paper.yml` still pushes the ledger from its `_ledger` worktree; `upload-pages-artifact` leaves out dotfiles since v4, so `include-hidden-files: true` keeps `site/.nojekyll` in the published site as before.
- **CI runs pandas 3.** `requirements.txt` asks for `pandas>=2.0`, and pip installs the newest. The reference now spells out `pct_change(fill_method=None)`, whose default changed between pandas 2 and 3 (cpp/DECISIONS.md, D-015).

## Python test suites

Run with `pytest` from the repository root. Config is in `pytest.ini`.

| File | What it checks |
|---|---|
| `tests/test_split_and_lock.py` | The OOS loaders refuse to run without `acknowledge_lock=True`, and they refuse before any file is read. The IS/OOS split on a synthetic panel puts every IS date before every OOS date, with no overlap and nothing lost, and the metadata matches the files. |
| `tests/test_signal.py` | **No look-ahead.** Shocking prices after date *t*, or inside the skipped month, leaves the signal on *t* bit-for-bit unchanged. Shocking prices inside the lookback window does change it, which proves the test can fail. Also checks the value against the formula, NaN warm-up, and the zero-volatility guard. |
| `tests/test_portfolio.py` | Rebalance dates fall on the last trading day of each month. Then: vol filter before the signal ranking, equal weights, the weight cap, the minimum universe size, missing inputs, misaligned inputs. |
| `tests/test_backtest.py` | NAV, weight drift and transaction costs over three days, against a hand calculation. Weights set at a close earn nothing that day. Exited names stop contributing. Metrics on a known NAV. The equal-weight benchmark. |
| `tests/test_rebalance.py` | Order planning (buy, sell, full exit, never selling more than is held, tiny trades and missing prices skipped). A dry run never touches the broker. Replay against a fake broker: only orders that never executed are resubmitted, and filled, accepted, partially filled and unconfirmable orders are left alone. |
| `tests/test_token_bucket.py` | In-process bucket with a fake clock: burst, refill, capacity cap, `acquire()` waiting. **Integration:** the Redis Lua script's burst and refill, and its atomicity — 16 threads × 10 requests at one instant are granted exactly the 60-token capacity. |
| `tests/test_kernel.py` | **The C++ backtest kernel against the Python reference** (cpp/DECISIONS.md, D-015). On random panels with the gaps real data has (late listings, a delisting, a trading halt) and four parameter sets, including the volatility filter and a binding weight cap: the same rebalance dates, tickers and weights exactly, and signals, NAV, returns and costs to 1e-12. Also the out-of-sample window as `strategy.run --oos` and `backtest.run --oos` set it up, sweep metrics against `compute_metrics`, quantiles equal to pandas bit for bit, and the same errors. With the research data present, it reproduces the published in-sample and out-of-sample backtests. |
| `tests/test_vectorized.py` | **The speed-up ablation's numpy pipeline** (`backtest/vectorized.py`, cpp/DECISIONS.md D-016). Each of its four variants (two-pass or running-sum windows, every day or month-ends) against the reference on random panels with gaps and four parameter sets, including a binding weight cap that leaves cash: the same picks exactly, signals and NAV to 1e-12. Signals and filter volatility against the reference's on every day, not only month-ends, so the first day a window fills is checked. The pandas variant with running sums: its signals equal the reference's on every day, the reference's portfolio and NAV code then gives the same picks and NAV, and a name below the 1e-6 volatility guard gets no signal. Every-day and month-end runs read the same rows; two-pass and running sums agree to 1e-11; metrics equal `compute_metrics`. The C++ variants against the reference, the timed sweep against the sweep, and unknown window methods rejected. With the research data present, every variant reproduces the frozen in-sample parameters. |
| `tests/test_site_export.py` | The public site's data. `strategy.json` passes a content check that allows only derived results: an allow-list of fields, NAV series that start near 1, drawdowns in [−1, 0], portfolio weights in (0, 1]. Each way of slipping in market data (an extra field, a price series, a price in place of a weight) is rejected. `engine.json` matches a fresh parse of `docs/cpp/BENCHMARKS.md`, so the site cannot drift from the benchmark record. `itch.json` (the NASDAQ day) matches a fresh parse of `docs/cpp/BENCHMARKS.md` and D-021/D-022 in `docs/cpp/DECISIONS.md`, with its headline figures pinned; its content check allows whole-day aggregates only and rejects an extra field at any level (a symbol list, per-order data) and a default window without a timing. `sweep.json` (the parameter sweep) passes its own allow-list check: parameters and metrics only, cells matching the axes, the frozen parameters on the grid, speed and agreement figures present, an in-sample window, and the ablation: exactly the nine variants in order, allow-listed fields, positive times, and scaling series that match their axis; the headline speed equals the ablation's pandas and production rows. `attribution.json` passes its own check (allow-listed keys, finite numbers, SPY as a growth-of-1 series, R² in [0, 1], decompositions that add up), and its dates and totals match `strategy.json`. Its in-sample variant test has the three expected rankings, and its "strategy" row equals the in-sample window's full model. |
| `tests/test_linux_bench.py` | The Linux benchmark summary (`scripts/linux_bench.py`, cpp/DECISIONS.md D-024). Medians across rounds and the speed-up as the ratio of medians; the CPU model from `lscpu`; the parser on real `engine_bench` output. Each failed check is reported and makes the run fail: an inconsistent throughput or latency run, runs with different message counts, a count other than the day's, implementations that disagree on the trade checksum, a missing book or implementation, books run a different number of rounds. |
| `tests/test_attribution.py` | **Factor attribution** ([ATTRIBUTION.md](ATTRIBUTION.md)). The factor-file parser reads the first table in decimals and refuses a missing header, short rows, missing-value markers and dates out of order; the two files must share a vintage. OLS recovers known coefficients, and its Newey-West covariance equals a term-by-term loop implementation of the formula for 0, 1 and 4 lags (and statsmodels, when installed). SPY's total return adds the dividend on the ex-date. The decomposition adds up to the excess return over the risk-free rate; capture is measured separately on up and down days; a missing factor day is an error, never a dropped row; the entry day stays out of the regressions. With the research data present, the totals match the backtests' NAV. |
| `tests/test_paper_live.py` | **Scheduled paper trading** ([PAPER_TRADING.md](PAPER_TRADING.md)). The last completed session (45 minutes after the close, weekends, Thanksgiving, the early close the day after), whether the market is open (open and close to the minute, a weekend, the early close, summer time, a holiday) and month-end sessions from the NYSE calendar, including a month ending on a weekend. Bars dated in New York time. On a synthetic panel served by a fake Alpaca client, the targets equal the research code's; moving every price after the rebalance date leaves them unchanged; missing bars on that date stop the run. The target and order checks refuse each unsafe case. Daily runs against a fake broker: a dry run sends nothing; a name that stopped trading before the signal date is not ranked, although cleaning fills its price; targets the broker does not trade are held as cash and untradable holdings get no order, and too many untradable targets refuse the rebalance; an executed run sends sells first, sells names outside the targets in full, reports holdings without a price, and does nothing more the same day; the next day records fills (and checks again an order not yet final) and equity from the start; a missed month-end is traded by the next run; a run while the market is open defers the rebalance, and the next run after the close executes it; with the fake data client refusing queries into the last 15 minutes, as the data plan does, runs late in the evening and just after midnight still succeed; open orders block a rebalance; a rejected order leaves the month pending until a later run completes it, and the fills then cover the earlier attempt's orders too; a fill list shorter than the orders sent is checked again. With the research data present, the live code reproduces the frozen backtest's holdings at all six out-of-sample month-ends. |
| `tests/test_paper_site.py` | The site's paper-trading data. Growth of the account and of SPY from the ledger, rebalances latest first with fills, turnover and names in and out, holdings from the latest executed rebalance; dry and partial runs are never shown; the not-started cases; targets the broker could not trade are not listed as holdings; orders of an earlier partial attempt are counted, with turnover over each attempt's own equity. The payload holds no dollar amounts or prices, and the content check rejects extra or missing keys, a price series, a summary that disagrees with the series, more fills than orders, and holdings from another rebalance. |
| `tests/test_paper_watchdog.py` | The paper-trading watchdog (PAPER_TRADING.md, P-014). The session due at a given time from the NYSE calendar: the cut-off to the minute, a weekend, Thanksgiving and the early close after it, Christmas and New Year's Day. A ledger that is up to date passes; a missed session, equity behind the session, no equity rows and no ledger at all are each reported; equity is not required before the first rebalance; a weekend and Christmas are never reported. With orders on, a month-end that is missing, a dry run or partial is reported, and none of these without orders. The command exits with an error only when the ledger is behind. |
| `tests/test_second_oos.py` | The second out-of-sample window ([ROBUSTNESS.md](ROBUSTNESS.md), R-001): it starts after the first window and ends on a completed month, across a holiday; the loaders refuse without the lock; data after the cut-off is dropped; positions use only lookback before the window and stay inside it; the run uses the frozen parameters, writes its result once and then refuses. |
| `tests/test_queue_records.py` | The queue study's record file (`queue_study/records.py`, [cpp/DECISIONS.md](cpp/DECISIONS.md) D-026): the numpy dtype has the C++ record's byte offsets; records read back in chunks; a wrong magic, version, record size, a short header or a cut record is refused. End to end: `itch_queue` on a synthetic ITCH day picks the most active instruments, writes the expected records (orders ahead, attribution, fills, midpoints) and the same bytes on both books. Skipped without the tool; a failure in CI (`ALPHALOOP_REQUIRE_KERNEL=1`). |
| `tests/test_robustness.py` | Sharpe precision and cost sensitivity ([ROBUSTNESS.md](ROBUSTNESS.md), R-002, R-003). Moments of a known series; the Sharpe ratio equals `compute_metrics`; the standard error reduces to the normal formula, and fat tails widen it; the 95% interval covers the true Sharpe 92–98% of the time over 400 simulated years; PSR is one half at the observed Sharpe; the expected best-of-N Sharpe grows with N and matches simulation; the deflated Sharpe is the PSR at that threshold; the minimum track record brings PSR to the level; the bootstrap is reproducible and near the formula. Costs: reruns equal the engine, returns fall as the cost rises, the break-even cost brings the return to zero, and its edge cases. |
| `tests/test_db_integration.py` | **Integration.** The audit, bar and position upserts update rows instead of duplicating them, and surrogate keys stay unchanged. Every execution status fits the audit table. Replay results round-trip through PostgreSQL. `init_db()` migrates old schemas. The `/health` endpoint reports both dependencies. |
| `tests/test_api.py` | **The HTTP service and the quote cache**, with a fake broker and market data. `/rebalance` is a dry run unless told otherwise, logs every planned order under its run id, prices names held but no longer targeted (without that price their exit order is skipped) and sells them in full; a broker failure returns 502 with the run id and writes nothing. `/rebalance/replay` needs a run id and writes back under the same one. `/ingest` reports a missing Parquet file and persists one that exists. `/status`, `/ingest` and `/audit` return a clean error when the database is down. The quote cache fetches a price once and serves it until its TTL, keeps entities apart, and fetches directly when Redis is absent or fails. **Integration:** `/status` counts equal the tables'; a dry-run `/rebalance` reads back from `/audit`, and two replays in a row leave every row a skipped dry run without touching the broker; the cache on a real Redis sets the TTL. |

Total: **340 tests** — 322 unit tests and 18 integration tests. The
real-data tests in `tests/test_kernel.py` and `tests/test_vectorized.py` and the ones in
`tests/test_attribution.py` and `tests/test_paper_live.py` skip where the
research data is absent, as in CI.

The site has its own 31 tests (`site/tests/`, run with
`node --test site/tests/*.test.mjs` after `scripts/build_wasm.sh`):
- 22 for the JavaScript helpers: scales and tick generation, nearest-point lookup for the hover layer, number formatting, price parsing, depth-bar scaling and the trade tape for the live order book, and the heatmap's colour ramp, range and rank.
- 9 against the compiled WebAssembly module: argument checks at the JavaScript boundary (non-integer, NaN and out-of-range input), conversions, consistency with the engine over random flow, and a speed-test checksum pinned to the native build ([cpp/TESTING.md](cpp/TESTING.md#native-and-webassembly-builds-agree)).

Integration tests connect to `TEST_DATABASE_URL` and `TEST_REDIS_URL`. Defaults are
`localhost:55432` and `localhost:56379`, so they never collide with the
docker-compose stack. These values override `DATABASE_URL` / `REDIS_URL`
before any connection is made, so a developer's `.env` is never used by the
tests. Every row a test writes carries a unique prefix and is deleted after the test.

```bash
# Throwaway services for the integration tests
docker run -d --rm --name alphaloop-test-pg -e POSTGRES_USER=quant -e POSTGRES_PASSWORD=quant \
  -e POSTGRES_DB=quant_test -p 55432:5432 postgres:16
docker run -d --rm --name alphaloop-test-redis -p 56379:6379 redis:7
pytest
```

## Code checks: what the first run found (2026-12-24)

The first `ruff` and `mypy` runs reported 37 findings each. None was a bug
in behaviour; every fix keeps what the code does, checked by the full suite,
the kernel tests and byte-identical site data.

- **Paired lists.** 14 `zip()` calls paired columns of one table or lists
  built to the same length. They now say `strict=True`, so a length mismatch
  would raise instead of dropping rows silently.
- **Alpaca's SDK types.** `TradingClient` methods are declared to return a
  model or a raw dict, the latter only with `raw_data=True`, which
  `paper_trading/client.py` never sets. The calls in
  `paper_trading/rebalance.py` now state the model type. Account amounts the
  SDK declares optional (equity, cash, buying power, a position's market
  value) were passed to `float()`, which would fail on a missing one with an
  unclear `TypeError`; they still fail, now with a `ValueError` naming the
  field.
- **A loop variable in a function.** In `scripts/bench_ablation.py` a
  function defined inside a loop read the loop's `exact`; it was called
  within the same iteration, so the value was right. It now binds it as a
  default argument.
- **Leftovers.** Unused imports and an unused variable (`oos_cov` in the
  bias-free audit script; its table loops over every sample, OOS included).
- **Types the checker could not infer.** A parameter reused for a pandas
  `Timestamp` (`paper_trading/live.py`, now a new name), empty containers
  without annotations, optional arrays used after a check mypy cannot follow
  (`backtest/vectorized.py`: an explicit error if a panel lacks running sums,
  and an assertion), the compiled kernel module.

## Bug found: replay outcomes rejected by the audit table

**Found by** `test_audit_stores_every_status_the_executor_produces`, on its first
run against a real PostgreSQL.

**Defect.** `orders_audit.status` was `VARCHAR(16)`, but replay writes
`partial_needs_rebalance` (23 characters) and `unknown_needs_check` (19).

**Impact.** `POST /rebalance/replay` submits orders first and writes the audit
trail afterwards, in one transaction. When any row in a run reached one of those
two states, the whole write failed and rolled back. The orders already resubmitted
to the broker were then never recorded: their rows still read `error` with no
order id, so the next replay would submit them again. That is the double
submission replay exists to prevent.

**Fix** (`db/schema.py`):
- Widened the column to `VARCHAR(32)`, defined once as `STATUS_LEN`.
- `create_all` never alters an existing table, so `init_db()` now widens the column in databases created earlier. This is a catalog-only change in PostgreSQL and is a no-op once applied.
- Covered by `test_init_db_widens_status_column_in_existing_databases`.

**Why earlier testing missed it.** The replay logic was only ever exercised with
mocked database calls. The column limit exists only in a real database.

## Verification runs

| Date | Change | Environment | Result |
|---|---|---|---|
| 2026-12-28 | Queue-study records (uncommitted) | macOS, Python 3.13, research data present | `tests/test_queue_records.py` 9/9, including the end-to-end run; without the tool 8 pass and 1 skips, or fails with `ALPHALOOP_REQUIRE_KERNEL=1`; full suite 394 pass, 19 skipped (services not running); ruff and mypy clean |
| 2026-12-26 | Robustness results and site (uncommitted) | macOS, Python 3.13, research data present | `tests/test_robustness.py` 16/16; `tests/test_site_export.py` 67/67 (robustness content check and its agreement with `strategy.json`; attribution with a window that ends at the factor data); full suite 385 pass, 19 skipped (services not running); ruff and mypy clean; site tests 33/33 |
| 2026-12-26 | Second out-of-sample window (PR #45) | macOS, Python 3.13, research data present | `tests/test_second_oos.py` 12/12; full suite 358 pass, 19 skipped (services not running); ruff and mypy clean |
| 2026-12-25 | Paper-trading watchdog (uncommitted) | macOS, Python 3.13, research data present | `tests/test_paper_watchdog.py` 23/23; full suite 346 pass, 19 skipped (services not running); ruff and mypy clean; 7 of 7 planted bugs caught; checked against the live ledger (PAPER_TRADING.md, Verification) |
| 2026-12-24 | Tests for the HTTP service and the quote cache, coverage floor (uncommitted) | macOS, Python 3.13, PostgreSQL 16 and Redis 7 in local containers, `ALPHALOOP_REQUIRE_SERVICES=1`, research data present | `tests/test_api.py` 19/19; full suite 339 pass, 1 skipped (statsmodels not installed); coverage of the core packages 81% (`api/app.py` 27% → 97%, `ratelimit/quote_cache.py` 25% → 100%), above the 78% floor; ruff and mypy clean. Two planted bugs: pricing only the targets fails 4 tests; a replay that no longer recognises its own `skipped_dry_run` rows fails the round trip (it passed with a single replay, so the test now replays twice). `site/data/engineering.json` regenerated: the test count only |
| 2026-12-24 | Python code checks (PR #39; CI run #110 on `main`: core coverage 76%) | macOS, Python 3.13.9, pandas 2.2.3, kernel built, `ALPHALOOP_REQUIRE_KERNEL=1`, research data present; mypy also run with pandas 3.1.2 and numpy 2.5.5 | ruff (37 findings) and mypy (37 errors in 10 files) clean after the fixes; full suite 305 pass, 16 skipped (services not running), including the kernel and vectorized tests 98/98; `site/data/*.json` regenerated byte for byte the same, and `paper.json` built from the live ledger by the old and the new `scripts/paper_site.py` identical; coverage of the core packages 72% (database and Redis code untested here: their integration tests need the services) |
| 2026-12-23 | Linux benchmark configurations (uncommitted) | macOS, Python 3.13.9, pandas 2.2.3, fresh environment without the kernel, research data present | `tests/test_linux_bench.py` 11/11 (3 new: a missing book, unequal rounds, a missing implementation); full suite 305 pass, 16 skipped (services not running, kernel not built); mutants of the new checks 3/3; workflow steps simulated with stub binaries, including three failure cases |
| 2026-12-22 | Linux benchmark summary (uncommitted) | macOS, Python 3.13.9, pandas 2.2.3, fresh environment without the kernel, research data present | `tests/test_linux_bench.py` 8/8; full suite 302 pass, 16 skipped (services not running, kernel not built); mutants 8/8 (two survived the first tests; fixtures and a test added) |
| 2026-12-22 | Twenty NASDAQ days on the site (uncommitted) | macOS, Python 3.13.9, pandas 2.2.3, fresh environment without the kernel, research data present | `tests/test_site_export.py` 54/54 (3 new: the twenty-day totals, a day-share range check, an extra day field rejected); full suite 294 pass, 16 skipped (services not running, kernel not built); site 31/31; page checked in headless Chrome ([SITE.md](SITE.md), Verification) |
| 2026-12-19 | Site in two layers, overview, hero day count (uncommitted; page code only) | macOS, Python 3.13.9, pandas 2.2.3, fresh environment without the kernel, research data present | Full suite 291 pass, 16 skipped (services not running, kernel not built); site 31/31; page checked in headless Chrome ([SITE.md](SITE.md), Verification) |
| 2026-12-19 | NASDAQ day on the site (uncommitted) | macOS, Python 3.13.9, pandas 2.2.3, fresh environment without the kernel, research data present | `tests/test_site_export.py` 51/51; full suite 291 pass, 16 skipped (services not running, kernel not built); site 31/31; mutants 8/8 |
| 2026-12-15 | Ablation, pandas step split (uncommitted) | macOS, Python 3.13.9, pandas 2.2.3, kernel built, research data present | `tests/test_vectorized.py` 77/77; full suite 285 pass, 15 skipped (services not running); site 31/31; pandas-variant mutants 5/5 |
| 2026-12-15 | Speed-up ablation (uncommitted) | macOS, Python 3.13.9, fresh environment with pandas 3.1.2 and numpy 2.5.5 (as CI installs), `ALPHALOOP_REQUIRE_KERNEL=1` | `tests/test_vectorized.py` and `tests/test_kernel.py` 88/88 |
| 2026-12-15 | Speed-up ablation (uncommitted) | macOS, Python 3.13.9, pandas 2.2.3, numpy 2.5.5, kernel built, research data present | `tests/test_vectorized.py` 67/67; full suite 275 pass, 15 skipped (services not running); site 31/31; mutants 8/8 (numpy) and 6/6 (C++) |
| 2026-12-11 | Bar queries end at noon (uncommitted) | macOS, Python 3.13, fresh environment from the three requirements files plus statsmodels, kernel built, research data present | `tests/test_paper_live.py` 60/60; full suite 200 pass, 15 skipped (services not running); mutants P28 and P31 killed |
| 2026-12-08 | Market-hours rule, morning run (uncommitted) | macOS, Python 3.13, pandas 2.2.3, kernel built, research data present | `tests/test_paper_live.py` 58/58 and `tests/test_paper_site.py` 22/22; full suite 198 pass, 15 skipped (services not running); site 31/31; mutants 30/30 |
| 2026-12-07 | Fills of an earlier attempt, second run moved (uncommitted) | macOS, Python 3.13, pandas 2.2.3, kernel built, research data present | `tests/test_paper_live.py` 47/47 and `tests/test_paper_site.py` 22/22; full suite 187 pass, 15 skipped (services not running); site 31/31; mutants 27/27 |
| 2026-12-07 | Untradable names (uncommitted) | macOS, Python 3.13, pandas 2.2.3, kernel built, research data present | `tests/test_paper_live.py` 45/45 and `tests/test_paper_site.py` 21/21; full suite 184 pass, 15 skipped (services not running); site 31/31 |
| 2026-12-07 | Scheduled paper trading (uncommitted) | macOS, Python 3.13, pandas 2.2.3, kernel built, research data present | `tests/test_paper_live.py` 42/42 and `tests/test_paper_site.py` 20/20; full suite 180 pass, 15 skipped (services not running); site 31/31 |
| 2026-12-07 | Scheduled paper trading (uncommitted) | `ubuntu:24.04`, only `paper_trading/requirements.txt` + pytest: pandas 3.1.2, numpy 2.5.5, pandas_market_calendars 5.7.0, alpaca-py 0.45.0, no research data | 59 pass, 1 skipped (the real-data test) |
| 2026-12-07 | Factor attribution (uncommitted) | macOS, Python 3.13, pandas 2.2.3, numpy 2.5.5, kernel built, research data present | 116 pass, 15 skipped (services not running); `tests/test_attribution.py` 25/25 with statsmodels 0.15 installed |
| 2026-12-07 | Attribution review (uncommitted) | macOS, Python 3.13, research data present | `tests/test_attribution.py` and `tests/test_site_export.py` 61/61; full suite 118 pass, 15 skipped (services not running); site 31/31 |
| 2026-12-07 | Factor attribution (uncommitted) | Node 22.17 | Site 31/31 pass |
| 2026-12-07 | Factor attribution (uncommitted) | `ubuntu:24.04`, pandas 3.1.2, numpy 2.5.5, no statsmodels, no research data (as in CI) | `tests/test_attribution.py` and `tests/test_site_export.py`: 57 pass, 2 skipped (the statsmodels comparison and the real-data test) |
| 2026-12-06 | Backtest kernel (uncommitted) | macOS, Python 3.13, pandas 2.2.3, kernel built | 80 pass, 15 skipped (services not running) |
| 2026-12-06 | Backtest kernel (uncommitted) | `ubuntu:24.04`, Python 3.12, pandas 3.1.2, numpy 2.5.5, kernel built with GCC 13.3 | `tests/test_kernel.py` 19 pass, 2 skipped (no research data); `test_backtest.py`, `test_signal.py`, `test_portfolio.py` 20/20 |
| 2026-12-06 | Backtest kernel (uncommitted) | Node 22.17 | Site 31/31 pass |
| 2026-12-06 | Live order book (uncommitted) | Node 22.17, WebAssembly built with Emscripten 4.0.10 | Site 27/27 pass |
| 2026-12-06 | Live order book (uncommitted) | macOS, Python 3.13 | `tests/test_site_export.py` 14/14 pass |
| 2026-12-05 | Showcase site (uncommitted) | macOS, Python 3.13, PostgreSQL 16 + Redis 7 in Docker, `ALPHALOOP_REQUIRE_SERVICES=1` | 65/65 pass |
| 2026-12-05 | Showcase site (uncommitted) | Node 22.17 | Site JS 10/10 pass |
| 2026-12-05 | CI on GitHub, PR #4 (run 47523900373) and `main` after merge (run 47524092263) | GitHub-hosted ubuntu-24.04, x86-64 | All four jobs pass |
| 2026-12-05 | CI setup (uncommitted) | macOS, Python 3.13, PostgreSQL 16 + Redis 7 in Docker | 51/51 pass |
| 2026-12-05 | CI setup (uncommitted) | `python:3.11-slim` container (CI's Python version), same services | 51/51 pass |
| 2026-12-05 | CI setup (uncommitted) | Services unreachable, local mode | 36 pass, 15 skipped |
| 2026-12-05 | CI setup (uncommitted) | Services unreachable, `ALPHALOOP_REQUIRE_SERVICES=1` | 36 pass, 15 errors (as intended) |
| 2026-12-05 | CI setup (uncommitted) | `ubuntu:24.04` container, GCC 13.3 and Clang 18.1, `-Werror` | C++ 60/60 with each compiler; benchmark checksums agree |
| 2026-12-05 | CI setup (uncommitted) | `ubuntu:24.04`, Clang 18.1, ASan + UBSan, 200,000 ops/seed | C++ 60/60 |

The containers run arm64 on Apple M1; GitHub's runners are x86-64.

## Mutation testing

Each mutant plants one realistic bug in the pipeline; the suite must fail on
every one. Run with services available and `ALPHALOOP_REQUIRE_SERVICES=1`.

The backtest kernel's mutants run against `tests/test_kernel.py` as well as
GoogleTest; they are recorded with the C++ runs
([cpp/TESTING.md](cpp/TESTING.md), run 5: 12/12 killed by each suite; run 6,
the ablation's variants: 6/6; run 7, the ITCH reader: 11/11; run 8, the
book storage for real data: 23/23 after one added test; run 9, the
day's replay: 15/15; run 10, the audit: 19/19 after one added test).

**Run 7 — 2026-12-19, the NASDAQ day on the site**

Mutants target `build_itch` and `check_itch_payload` in `scripts/export_site_data.py`; run against the `itch` tests in `tests/test_site_export.py`.

| Mutant | Bug planted | Result |
|---|---|---|
| I1 | Fields of each book timing not checked | killed |
| I2 | Fields of each queue row not checked | killed |
| I3 | Fields of each latency row not checked | killed |
| I4 | Default window without a timing accepted | killed |
| I5 | First latency row (adds) skipped | killed |
| I6 | Time read from the first run instead of the median | killed |
| I7 | Queue share read off by 0.001 points | killed |
| I8 | Top-level fields not checked | killed |

**Score: 8/8 killed.**

**Run 6 — 2026-12-15, the ablation's numpy pipeline**

Mutants target `backtest/vectorized.py`; run against `tests/test_vectorized.py`.

| Mutant | Bug planted | Result |
|---|---|---|
| N1 | Running-sum variance with ddof = 0 | killed |
| N2 | Two-pass standard deviation with ddof = 0 | killed |
| N3 | First full momentum window one day late | killed (after a new test) |
| N4 | Volatility filter keeps the riskiest names | killed |
| N5 | Names tied with the cut-off dropped | killed |
| N6 | Cost charged at half the rate | killed |
| N7 | Cash left out of the NAV | killed |
| N8 | Returns start a day late after each rebalance | killed |

**Score: 8/8 killed.** N3 first survived: the tests compared month-ends only,
and on the random panels no month-end fell on the first day a window is
full. `test_signals_match_reference_on_every_day` now compares signals and
filter volatility with the reference on every day, and kills it.

Then the pandas variant with running sums (`pandas_prefix_signals`):

| Mutant | Bug planted | Result |
|---|---|---|
| N9 | Window completeness checked one return short | killed |
| N10 | Momentum window not skipped | killed |
| N11 | Running-sum variance with ddof = 0 | killed |
| N12 | Missing returns not counted | killed |
| N13 | Volatility guard (1e-6) removed | killed (after a new test) |

**Score: 5/5 killed.** N13 first survived: no random name had volatility
below the guard. A test with a perfectly flat price did not kill it either,
because a zero variance divides 0 by 0 and gives NaN with or without the
guard. `test_pandas_running_sums_guard_zero_volatility` uses a price that
moves by 1e-10, nonzero volatility under the guard, and kills it.

**Run 5 — 2026-12-07, scheduled paper trading**

Mutants target `paper_trading/live.py`, `daily.py`, `ledger.py` and
`scripts/paper_site.py`; run against `tests/test_paper_live.py` and
`tests/test_paper_site.py`, with the research data present and
`PYTHONDONTWRITEBYTECODE=1`.

| Mutant | Bug planted | Result |
|---|---|---|
| P1 | No settle time after the close | killed |
| P2 | Calendar read only up to the run date, so a month counts before it ends | killed |
| P3 | Panel end not checked against the rebalance date | killed |
| P4 | Panel runs past the signal date | killed |
| P5 | Target weight-sum check removed | killed |
| P6 | A sale larger than the holding allowed | killed |
| P7 | Buys beyond the account's equity allowed | killed |
| P8 | Orders sent in ticker order, not sells first | killed |
| P9 | Open orders ignored | killed |
| P10 | A rebalance with rejected orders counted as executed | killed |
| P11 | A dry run starts the record | killed |
| P12 | Portfolio history before the start kept | killed |
| P13 | An executed record can be overwritten | killed |
| P14 | Orders still open treated as final, so their fills are never recorded | killed (after a new test) |
| P15 | Orders never sent counted on the site | killed |
| P16 | Growth computed from the last day instead of the first | killed |
| P17 | Allow-list check removed from the site export | killed |
| P18 | Dry runs shown on the site as trades | killed (after a new test) |
| P19 | A name with no trade on the signal date ranked | killed |
| P20 | Untradable targets planned | killed (after a sharper test) |
| P21 | No limit on the share of untradable targets | killed |
| P22 | Untradable holdings priced, and so sold | killed (after a sharper test) |
| P23 | Untradable targets listed as holdings on the site | killed |
| P24 | An earlier attempt's orders left out of the fills | killed |
| P25 | A fill list shorter than the orders sent treated as complete | killed |
| P26 | Turnover over the final attempt's equity only | killed |
| P27 | An earlier attempt left out of turnover | killed |
| P28 | Orders sent while the market is open | killed |
| P29 | The close counted as open | killed |
| P30 | The open counted as closed | killed |
| P31 | Bar queries end at 23:00, into the last 15 minutes | killed |

**Score: 31/31 killed** (P1–P18 first, at 18/18 after a first pass of 16/18; then P19–P23 with all 23 rerun; then P24–P27 with all 27 rerun; then P28–P30 with all 30 rerun; then P31, run with P28). P14 survived because
in every test the orders were filled by the time fills were first checked; a
test now checks fills before the open and again after. P18 survived because
the only dry-run case had not started trading, which returns before reading
any record; a test now adds a dry run and a partial run to a running ledger.

P19–P23 were added with the fix for untradable names
([PAPER_TRADING.md](PAPER_TRADING.md), P-009), all 23 then run again. P20
and P22 first survived. Their test used three untradable targets, and the
held untradable name had no price, so another guard did the same job. With
four targets (over the 5% missing-price limit) and a priced holding, each
mutant fails. One guard was redundant, a filter on the planned orders that
repeated the price filter, and it was removed.

P24–P27 were added with the fix for an earlier attempt's fills
([PAPER_TRADING.md](PAPER_TRADING.md), P-011). P15 now plants its bug in
`ledger.sent_orders`, where the filter on order ids moved. P28–P30 were
added with the market-hours rule (P-012).

**Run 4 — 2026-12-07, factor attribution**

Mutants target `attribution/` and `scripts/attribution.py`; run against
`tests/test_attribution.py` and `tests/test_site_export.py`, with the research
data present (for A15) and with `PYTHONDONTWRITEBYTECODE=1`.

| Mutant | Bug planted | Result |
|---|---|---|
| A1 | Bartlett weight 1 − l/L instead of 1 − l/(L+1) | killed |
| A2 | No n/(n−k) small-sample correction | killed |
| A3 | Lag term not symmetrized (2Γ instead of Γ + Γ') | killed |
| A4 | Factor percentages not converted to decimals | killed |
| A5 | Factor files joined on all days, not common days | killed |
| A6 | Entry day kept in the regressions | killed |
| A7 | Contributions not annualized | killed |
| A8 | SPY dividends ignored | killed |
| A9 | Down-day capture computed on up days | killed (after a new test) |
| A10 | Missing factor days dropped silently | killed |
| A11 | Risk-free rate not subtracted | killed (after a new test) |
| A12 | SPY's first-day move counted | killed |
| A13 | Decomposition check removed from the export | killed |
| A14 | Growth-of-1 check removed, so prices would pass | killed |
| A15 | Backtest's `net_return` column used instead of the NAV | killed (real-data test) |

**Score: 15/15 killed**, after a first pass of 13/15. A9 survived because
the only capture test used a levered copy of SPY, whose up and down capture
are equal; a test with full upside and half the downside was added. A11
survived because the simulated risk-free rate was constant, so it moved into
alpha unnoticed; the decomposition test now checks the excess return against
r − RF directly.

The first attempt at this run reported every mutant from A5 on as killed by
the same test. The harness restored each file within the same second, and
A5's mutant has the same length as the original, so Python reused the
mutant's cached bytecode for the rest of the run. Rerun without bytecode
caching, the results above are per mutant.

**Run 3 — 2026-12-06, live order book: site helpers and WebAssembly bindings**

Mutants target `site/assets/js/lib/book.js` and `cpp/wasm/bindings.cpp`
(rebuilt with `scripts/build_wasm.sh` for each binding mutant); run against
`site/tests/`. The session layer behind the bindings is mutated in
[cpp/TESTING.md](cpp/TESTING.md) (run 4).

| Mutant | Bug planted | Result |
|---|---|---|
| J5 | Price parser accepts three decimals, so 1.234 is silently rounded | killed (1) |
| J6 | Bids and asks scaled separately, so equal sizes draw unequal bars | killed (1) |
| J7 | Trade tape keeps the oldest trade on top | killed (1) |
| B1 | Fractional quantity truncated instead of rejected | killed (1) |
| B2 | Every trade reported as buyer-initiated | killed (1) |

**Score: 5/5 killed.**

**Run 2 — 2026-12-05, showcase site data and helpers**

Mutants target the content check and benchmark parser in
`scripts/export_site_data.py` (run against `tests/test_site_export.py`) and the
site's helpers in `site/assets/js/lib/` (run against `site/tests/`).

| Mutant | Bug planted | Result |
|---|---|---|
| S1 | Field allow-list disabled | killed (4) |
| S2 | NAV start check removed, so a price series would pass | killed (1) |
| S3 | Drawdown check accepts positive values | killed (1) |
| S4 | Weight check removed, so a price would pass as a weight | killed (1) |
| S5 | Series-length check only rejects longer series | killed (1) |
| S6 | Latency range "83–84" read as its lower bound | killed (1) |
| S7 | Two benchmark sessions read as the first instead of their mean | killed (2) |
| J1 | Percentages formatted without rounding through `Number()`, so −0.00001 prints "−0.0%" | killed (1) |
| J2 | Hover snaps to the point left of the pointer, not the nearest | killed (1) |
| J3 | Tick steps of 2.5 never chosen | killed (2) |
| J4 | First trading day not marked as a month tick | killed (1) |

**Score: 11/11 killed.** A first version of J1 survived. It removed a guard
that turned out to be redundant: rounding through `Number()` already drops the
sign of zero. The guard was deleted and J1 rewritten to target the rounding
itself.

**Run 1 — 2026-12-05 (51 tests)**

| Mutant | Bug planted | Caught by |
|---|---|---|
| P1 | OOS loader ignores the lock | `test_oos_loaders_refuse_without_acknowledge_lock` |
| P2 | Momentum without the skip month | `test_momentum_ignores_the_skipped_month` |
| P3 | Vol filter uses a centred (future-looking) window | `test_filter_volatility_ignores_future_prices` |
| P4 | IS and OOS overlap by one day | `test_split_is_strictly_before_oos_with_no_overlap` |
| P5 | New weights earn the rebalance day's return | `test_nav_drift_and_costs_match_hand_calculation` |
| P6 | Transaction costs dropped | `test_nav_drift_and_costs_match_hand_calculation` |
| P7 | Sell quantity not capped at holdings | `test_plan_never_sells_more_than_is_held` |
| P8 | Replay recognises only the original `dry-run` status | `test_replay_results_round_trip_through_the_audit_trail` |
| P9 | Replay resubmits partially filled orders | `test_replay_resubmits_only_orders_that_never_executed` |
| P10 | Replay assumes "cancelled" when the broker is unreachable | `test_replay_resubmits_only_orders_that_never_executed` |
| P11 | Redis bucket never refills | `test_redis_bucket_burst_and_refill` |
| P12 | Local bucket has no capacity cap | `test_local_bucket_refills_with_elapsed_time_up_to_capacity` |
| P13 | Audit upsert inserts instead of updating | `test_audit_rewrite_updates_rows_instead_of_duplicating` |

**Score: 13/13 killed.** The run stops at the first failure (`pytest -x`), so
"caught by" names the first test to fail, not every test that would.
