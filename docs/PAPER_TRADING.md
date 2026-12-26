# Scheduled Paper Trading

The frozen strategy trading an Alpaca paper account on its own. A GitHub
Actions workflow runs after every US close. Every day it records the
account. On the last trading day of each month it rebuilds the target
portfolio from that day's data, using the out-of-sample parameters
unchanged, and sends the orders for the next open. Results are on the site
(section 03, "Paper trading").

```bash
python -m paper_trading.daily --ledger _ledger              # dry run: plans, sends nothing
python -m paper_trading.daily --ledger _ledger --execute    # sends orders to the paper account
python -m scripts.paper_site --ledger _ledger               # site data from the ledger
```

## Layout

```
paper_trading/live.py       NYSE calendar, Alpaca bars, target weights from the research code
paper_trading/daily.py      one daily run: fills, month-end rebalance, equity
paper_trading/ledger.py     the ledger files (meta, equity, one record per rebalance)
paper_trading/rebalance.py  order planner and submission (shared with the Flask API)
paper_trading/watchdog.py   daily check that the ledger holds the latest session
paper_trading/requirements.txt   what the workflow installs
scripts/paper_site.py       site/data/paper.json from the ledger, with a content check
.github/workflows/paper.yml the schedule
.github/workflows/paper-watchdog.yml   the daily check
tests/test_paper_live.py, tests/test_paper_site.py, tests/test_paper_watchdog.py
```

## Turning it on

1. Repository secrets `ALPACA_API_KEY` and `ALPACA_SECRET`: the paper account's keys. Without them each run does nothing.
2. Run the workflow once by hand (Actions → Paper trading → Run workflow). It is a dry run: it creates the `paper-ledger` branch with a dry-run record of the orders it would send, and starts CI on `main` to rebuild the site.
3. Repository variable `PAPER_TRADING_EXECUTE` = `true`. From the next run on, orders are sent. Removing the variable, or setting it to anything else, stops trading.
4. Notifications: GitHub's failed-workflow notice by email (Settings → Notifications → Actions, failed workflows only), so the watchdog below reaches the maintainer.

## How a run works

Each run (`paper_trading.daily.run`):

1. **Dates.** D is the last NYSE session whose close was at least 45 minutes ago. T is the last month-end session on or before D. Both come from the exchange calendar, so holidays and early closes are handled.
2. **Fills.** Orders from executed rebalances that have not reached a final state are looked up again, and their status, filled quantity and price are recorded.
3. **Rebalance**, if T has not been executed:
   - No rebalance while the market is open: the run leaves it to the next one after the close or before the open, so orders always fill at an open (P-012).
   - No rebalance while any order is still open.
   - Daily bars for the 503 names in `universe/sp500_constituents.csv`, over the 500 sessions ending on T: Alpaca, SIP feed, split-adjusted.
   - Cleaning with `cleaning.clean.clean_long`, the rules that built the research panel. Names that did not trade on T are left out of the ranking (P-009).
   - Target weights from `strategy.signal` and `strategy.portfolio` with `data/strategy/params_oos.json`.
   - Checks on the targets and on the planned orders (P-006). Targets that Alpaca no longer trades keep their weight in cash, and untradable holdings are left alone (P-009).
   - Orders sent sells first: market orders, notional for buys, share quantity for sells.
4. **Equity.** From the first executed rebalance on, the account's daily equity (Alpaca portfolio history) and SPY's daily total return (Alpaca, dividend-adjusted).
5. **Meta.** Last session recorded, next rebalance date, run time.

The workflow then commits the ledger to the `paper-ledger` branch and starts
CI on `main`. CI builds `paper.json` from the ledger and deploys the site
only after all six checks pass, as for any change.

## Monitoring

A failed run, a missed run, or a ledger that was not updated notifies the
maintainer automatically. A failed run triggers GitHub's own notice. A
second workflow, `paper-watchdog.yml`, checks the outcome once a day: the
ledger must hold the latest session and its equity, and, when orders are
on, the latest month-end rebalance must be executed. If not, it fails and
the same notice follows (P-014).

## Ledger

The ledger is on the `paper-ledger` branch, with one commit per run:

https://github.com/YuyangZ1/AlphaLoop/tree/paper-ledger

| File | Contents |
|---|---|
| `meta.json` | `start` (session of the first executed rebalance), `as_of`, `next_rebalance`, `last_run_utc` |
| `equity.csv` | `date, equity, spy_return`: one row per session from the start |
| `rebalances/YYYY-MM-DD.json` | Per month-end: mode (`dry-run`, `executed`, `partial`), the data used (panel window, tickers dropped and why, names with no trade on the signal date), every target with its weight and signal, targets and holdings Alpaca does not trade, the account before trading, every order sent with its id and status, names without a price, and the fills once known |

An executed record is never overwritten (`Ledger.write_rebalance` refuses).
A dry run's or partial run's record is replaced by the next attempt. A
partial attempt is kept inside the new record under `previous_attempts`.
Its accepted orders are real trades, so the fills and the site's counts cover
them too, earlier attempt first (`ledger.sent_orders`, P-011).

## Design decisions

### P-001: Targets rebuilt from fresh data, not read from the backtest

`paper_trading/run.py` (the earlier manual script) sent the last rebalance
stored in `positions_oos.parquet`. That file ends with the out-of-sample
window on 2026-06-05, so the account has held the same 93 names since a manual
run on 2026-06-21. A schedule needs each month's portfolio computed from
that month's prices. `live.targets_for` does it with the research code itself:
the same universe file, cleaning function, signal, portfolio construction
and frozen parameters. Only the data source is new (P-002). To share the
cleaning rules, the body of `cleaning.clean.clean()` was moved into
`clean_long()` without changing it. Rebuilt from the raw files, the research
panel is identical: `panel_long.parquet` and `close_wide.parquet` compare equal.

### P-002: Alpaca bars, and what that changes

The workflow needs a source it can reach every day within the free tiers.
Alpaca's free market data serves daily SIP bars for any symbol list in a few
paged requests (about 8 seconds for 503 names over two years), with the same
keys as the account. The research data came from Massive, one request per
ticker.

Checked against the research data (Verification):
- **Same code, same prices, same picks.** On the research panel, `compute_targets` gives the frozen backtest's holdings at all six out-of-sample month-ends, name for name. This is a test (`test_live_targets_reproduce_the_frozen_backtest_on_its_own_panel`).
- **Same names, different source.** Restricted to the 464 tickers in the research panel, Alpaca bars give 92 of the 93 names on 2026-05-29. Daily returns agree: median difference 0, and 0.4% of ticker-days differ by more than 1 bp. The largest gaps are spin-offs: DD on 2025-11-03 (Qnity), FTV, HON and LEN. Massive's split-adjusted series shows a spin-off as a price drop, such as −59% for DD. Alpaca adjusts for it, which is the economically right return. DD is the one name that differs.
- **The full universe.** The research panel has 464 of the 503 listed constituents: 31 were never downloaded, and 8 were dropped by the cleaning rules. Among the missing are MU, GE and AXP. With the whole list, the live portfolio has about 100 names (the top 20% of about 498). Compared with the backtest, 92 names are shared and 8 are added each month.

The live strategy therefore uses the full constituent list and Alpaca's
adjustments. The rules are unchanged; the input is more complete. One rule
is kept on purpose: BNY stays excluded. That rule exists because Massive
served a delisted predecessor's data, and Alpaca's BNY is the real one. It
is kept so that the live rules stay identical to the research rules.

### P-003: Month-ends from the exchange calendar

The backtest takes the last day of each month present in its price panel
(`monthly_rebalance_dates`). The panel ended on 2026-06-05, so that day
counted as a rebalance. Live, the data always ends today, so the same rule
would make every run a month-end. `live.month_end_sessions` reads the NYSE
calendar past the end of the month, so a session is the month's last only
when the calendar has no later session in that month.

### P-004: Signals at the close, orders for the next open

The backtest rebalances at the month-end close, using that close. Live, the
close is only known after the market closes, so the orders are market orders
filled at the next open: one session later than the backtest. The returns
include that gap, which is the cost of trading on closing prices. The run
waits 45 minutes after the close (`SETTLE`) for the day's bars to be final.
The workflow runs at 22:47 UTC and 02:17 UTC, after the close in winter and
summer, and at 13:17 UTC the next morning (P-010). A run that finds the market
open sends no orders (P-012).

### P-005: Ledger on its own branch; the site rebuilt by CI

`main` accepts changes only through pull requests with five passing checks,
so a daily bot commit cannot go there. The ledger goes to `paper-ledger`, a
branch with its own history and only ledger files. The workflow then starts
`ci.yml` on `main` with `workflow_dispatch`. That is the one event a
workflow's own token may trigger, so the site is still deployed only after
every check passes (S-012). `paper.json` is generated in CI, never committed.

### P-006: Safeguards

| Risk | Guard |
|---|---|
| Real money | `client.py` refuses any endpoint without "paper" in it |
| Trading by accident | Dry run unless `--execute`; the workflow passes it only when `PAPER_TRADING_EXECUTE` is `true` |
| A missed or delayed run | The latest month-end stays pending until executed, so the next run trades it |
| Trading twice | An executed month is never traded again, and its record is never overwritten |
| Stacking on unfinished orders | No rebalance while any order is open |
| A broken data pull | No bars for T stops the run. Targets must have 20–200 names, all in the universe, no duplicates, weights in (0, cap] summing to 0.9–1 |
| Bad orders | No sale larger than the holding; buys at most the account's equity; at most 5% of target names without a price |
| A target taken over or delisted | No trade on the signal date: not ranked. Untradable at the broker by the time of trading: held as cash, recorded; more than 10% of targets untradable refuses the rebalance (P-009) |
| A partly rejected rebalance | Recorded as `partial`; the run fails visibly and the next run replans from the actual holdings |
| Look-ahead | The panel ends on T, so later prices cannot reach the weights (a test moves every later price and gets the same targets) |
| Leaked keys | The secrets are passed only to the two steps that read them, not to `pip install` or git |
| Publishing data | `paper.json` holds returns since the start, counts and names; an allow-list check rejects anything else (`equity`, prices, notionals) |

### P-007: Equity and the benchmark

Equity is Alpaca's daily portfolio history, which is the account's own end-of-day
value. Returns start at the close of the session on which the first orders
were sent, so the first day's return includes the move into the new portfolio.
SPY uses Alpaca's split- and dividend-adjusted bars, so its return is a total
return, as in the attribution.

### P-008: The account's starting state

The paper account held 93 positions from the 2026-06-21 manual run (equity
$95,710 on 2026-12-04). The first scheduled rebalance replaces them: the dry
run on 2026-12-07 planned 93 sales and 91 purchases, about 182% of equity
traded. Later months trade only the names that change.

### P-009: Names that stopped trading

**Found on the first executed run** (2026-12-07, run 47790278323, ledger
commit 4842da8). Alpaca accepted 180 of the 184 orders. It rejected four buys,
AES, EA, TECH and WBD, as "asset is not active". The run recorded the
rebalance as `partial` and exited with an error, as designed (P-006). The 180
accepted orders were queued for the open.

**Cause.**
- EA and WBD stopped trading before 2026-11-20, when they were taken over. The cleaning rules carry a price over gaps of up to 30 sessions, and here that carried both names to the rebalance date at a stale price. Their momentum and volatility windows end a month earlier (skip month), so both looked like valid candidates.
- AES and TECH still traded on 2026-11-30 and were delisted on 2026-12-01 and 12-02, before the orders went out.

The backtest never met this: its data ended in June and covered names listed
when it was downloaded.

**Fix.** Two rules, one for each case:
- **A name must trade on the signal date to be ranked** (`live.targets_for`). This is the point-in-time version of the universe: on T only names that traded on T could be bought. The cleaning rules themselves are unchanged.
- **The broker's list of tradable assets is read before planning** (`daily.tradable_symbols`). A target Alpaca no longer trades keeps its weight in cash until the next rebalance. A holding it no longer trades gets no order. Both are recorded in the rebalance file, and neither fails the run. If more than 10% of the targets are untradable, the rebalance is refused instead, since that points to a data problem rather than a few corporate events.

**Effect on the 2026-11-30 rebalance.**
- No trade on 11-30: AVB, EA, EQR, KVUE and WBD are left out of the ranking.
- Targets: 99 instead of 100; EA and WBD out, CSX in.
- Not tradable: AES and TECH, about 2% of the account, held in cash until 12-31.
- The next run replans from the holdings that the 180 orders produced. It needs only the differences.

### P-010: Two scheduled runs per session

The first scheduled run, due at 22:30 UTC on 2026-12-07, never started. At
23:59 UTC the workflow had no scheduled runs, while it was active and GitHub
reported Actions as operational. GitHub's documentation says scheduled runs
can be delayed under load, most often at the start of the hour, and that
queued runs may be dropped when the load is high enough. Half past the hour
is a common choice too.

The schedule now has two runs per session at uncommon minutes: 22:47 UTC
(5:47 PM New York time in winter, 6:47 PM in summer) and 02:17 UTC the next
morning (9:17 PM or 10:17 PM). The second runs Tuesday to Saturday, so it
follows each weekday session.

Running more than once is safe by design: a later run finds the month-end
executed and the equity already recorded, so it only refreshes the record
(P-006). If every run of a day is dropped, the next run makes up the gap.

**A third run, in the morning.** Alpaca's daily portfolio history labels a
session's equity 01:00 UTC the next day, but that is the label, not when the
point appears. For 2026-12-07 it was missing at 00:29 UTC and at 04:08 UTC,
and present at 13:16 UTC on 12-08: Alpaca adds it overnight. So neither
evening run records the day's own equity, and the curve trailed by a day. (A
first reading took the label for the publication time and moved the backup
from 01:13 to 02:17 UTC for it; the morning run replaces that reasoning.)

The schedule adds 13:17 UTC, Tuesday to Saturday: 8:17 AM New York time in
winter, before the open, and 9:17 AM in summer, before it too. Delays can
push any run into the session; P-012 keeps such a run from trading.

GitHub's delays are real: the 02:17 UTC run of 2026-12-08 started at 13:15
UTC, eleven hours late, and the 22:30 UTC run of 2026-12-07 never started.

### P-011: Fills of an earlier partial attempt

A partial attempt's accepted orders are sent and filled like any other; only
the record's mode keeps the month pending. The fill check and the site read
only the orders of the attempt that completed the rebalance, so the first
attempt's 180 orders for 2026-11-30, most of that month's trading, would
never have had their fills recorded or counted. `ledger.sent_orders` now
gathers every order with a broker id, earlier attempts first, and the fill
check, the open-fill test and the site all use it. A record whose fill list
is shorter than its sent orders is checked again, which also picks up a
record written before this change. On the site, turnover adds each attempt's
orders over that attempt's own equity.

### P-012: No orders while the market is open

The strategy trades at the open after the signal: orders sent after a close
or before an open wait for it. A run that starts during the session would
send market orders that fill at once, at intraday prices. With GitHub's
delays this is not hypothetical; the 02:17 UTC run of 2026-12-08 started 75
minutes before the open. Its rebalance would have been fine, but a few more
hours would not.

`live.session_open(now)` checks the exchange calendar, early closes included.
While a session is open, `daily.run` still checks fills and records equity,
but a pending rebalance is reported as `deferred` and left to the next run
after the close or before the next open. Nothing is written for it, so the
month stays pending exactly as if the run had not happened.

### P-013: Bar queries end at noon of the last day

Run 8 (2026-12-10 04:12 UTC, 11:12 PM New York time) failed while fetching
SPY's bars: `subscription does not permit querying recent SIP data`. The
data plan refuses SIP queries that reach into the last 15 minutes, and every
bar query ended at 23:00 New York time on its last day. A run between 23:00
and 23:15 asked for exactly that window. Earlier runs had started at other
times, so it had not come up.

A daily bar is stamped at midnight New York time, so a query ending at noon
on its last day returns the same bars. Runs start at least 45 minutes after
the close (P-004), so noon is always hours before them. The same bound
serves the month-end panel, which would have failed the same way.

### P-014: A daily check of the ledger, not of the runs

A notice for failed runs misses the cases where nothing fails: GitHub drops
a scheduled run (P-010), or a run without the Alpaca keys does nothing and
succeeds. So the watchdog looks at the result instead. At 16:23 UTC it finds
the newest session whose next day has reached 14:30 UTC, an hour after the
13:17 run that records its equity, and fails if the ledger's `as_of` or
last equity row is older, or, with `PAPER_TRADING_EXECUTE` on, if the
month-end on or before it is not `executed`. Sessions come from the NYSE
calendar, so weekends and holidays are never reported. It reads only the
`paper-ledger` branch and needs no secrets. Alerts stay private: GitHub
notifies the maintainer, and nothing is posted to the repository.

## Verification

| Date | Check | Result |
|---|---|---|
| 2026-12-07 | `clean_long` refactor | Rebuilt from the 472 raw files: `panel_long.parquet` (232,000 rows) and `close_wide.parquet` equal to the stored files; the same 8 tickers dropped |
| 2026-12-07 | Live code on the research panel | Holdings equal the frozen backtest at all six out-of-sample month-ends (2025-12-31 to 2026-05-29), name for name, weight 1/93 |
| 2026-12-07 | Alpaca against Massive, research universe | 495 common days: median absolute return difference 0, 0.40% of ticker-days above 1 bp; largest DD 0.59 (spin-off, 2025-11-03), FTV 0.24, HON 0.057, LEN 0.031. 2026-05-29 picks: 92 of 93 shared (DD out, HUBB in) |
| 2026-12-07 | Alpaca, full universe, six month-ends | 100 names each month, 92 shared with the backtest; 497–499 tickers after cleaning; about 8 s per month for 503 names |
| 2026-12-07 | Dry run against the paper account (no orders sent) | D = 2026-12-04, T = 2026-11-30, next 2026-12-31. 503 tickers with bars, 498 after cleaning (BNY, PSKY, Q, SATS, SNDK dropped). 100 targets at 1%. 184 orders, sells first: 93 sales of $87,179, 91 purchases of $87,096, equity $95,710 |
| 2026-12-07 | Tests | 62 new (`tests/test_paper_live.py` 42, `tests/test_paper_site.py` 20); full suite 180 pass, 15 skipped (services not running); mutation run 5: 18/18 ([TESTING.md](TESTING.md)) |
| 2026-12-07 | `ubuntu:24.04`, only `paper_trading/requirements.txt` + pytest (pandas 3.1.2, numpy 2.5.5, pandas_market_calendars 5.7.0, alpaca-py 0.45.0) | 59 pass, 1 skipped (research data); `scripts.paper_site` without a ledger writes the not-started file |
| 2026-12-07 | The workflow's git steps, against a local bare repository | First run creates `paper-ledger` with only the ledger files; a second clone fetches it, commits and pushes on top; the CI step reads both days. `git worktree add --orphan` needs git 2.42, so the first run uses `checkout --orphan` instead |
| 2026-12-07 | First workflow run, dry run (run 47789540388; ledger commit 47fff84; CI 47789653700 started by it) | All steps pass. `paper-ledger` created with `meta.json` and the 2026-11-30 dry-run record, matching the local dry run: 503 tickers with bars, 498 after cleaning, 100 targets, 93 sales and 91 purchases ($87,177), no order ids. CI passed and redeployed; the section still shows "Scheduled" |
| 2026-12-07 | First executed run (run 47790278323; ledger commit 4842da8) | 180 of 184 orders accepted; AES, EA, TECH, WBD rejected as inactive; recorded `partial`, run failed as designed (P-009) |
| 2026-12-07 | PR #17 deployed (CI run 47793660911 on the PR, 47793954171 on `main`) | All five checks pass on both; on `main` the deploy job started at 09:51:57, after the last test job (09:51:52) |
| 2026-12-07 | The 180 orders accepted by the first executed run | All filled at the open: 93 sales, 87 purchases. After the close: 96 positions, equity $94,092, cash $3,124 (the four rejected buys' share) |
| 2026-12-07 | First scheduled run (due 22:30 UTC) | Never started; no scheduled run by 23:59 UTC, Actions operational (P-010) |
| 2026-12-07 | Run 3, started by hand (run 47953845824) | Executed. The month-end record `executed`, session 2026-12-07, `start` 2026-12-07; 89 orders (36 sales, 53 purchases), mostly small trades back to equal weights plus CSX; the 180-order attempt under `previous_attempts`. `equity.csv` not written: no 2026-12-07 point in the portfolio history yet (P-010). The first attempt's fills not tracked (P-011) |
| 2026-12-07 | Portfolio history, read only, 00:29 UTC on 12-08 | No point for 2026-12-07 yet; the daily points are stamped 01:00 UTC on the day after their session |
| 2026-12-07 | Run 4, started by hand (run 47984064001, 04:07 UTC on 12-08) | Fills for all 269 orders of 2026-11-30 (P-011): 180 filled (first attempt), 89 accepted (run 3's, queued for the open). Portfolio history, read only at 04:08 UTC: still no 2026-12-07 point, so `equity.csv` not written |
| 2026-12-08 | First scheduled run (run 48068250853; the 02:17 UTC run, started 13:15 UTC) | Success. `equity.csv` written: 2026-12-07, equity $94,127.81, the start. The 89 orders still before the open (88 accepted, 1 new). The site shows 1 trading day, 180 of 269 filled |
| 2026-12-10 | Run 8 (run 48470143403, scheduled, started 04:12 UTC) | Failed fetching SPY's bars: the data plan refuses SIP queries into the last 15 minutes, and the query ended at 23:00 New York time (P-013). Nothing written; runs 9–13 succeeded and recorded every session |
| 2026-12-11 | Ledger after run 13 | `equity.csv` 2026-12-07 to 12-10; all 269 orders filled; the site shows four sessions |
| 2026-12-25 | Watchdog (P-014) | `tests/test_paper_watchdog.py` 23/23; 7 of 7 planted bugs caught (due time, next-day shift, each of the three checks, a dry run counted as executed, exit code). On the live ledger at 03:17 UTC on 12-26: up to date through 2026-12-24; the same ledger checked as of 2026-12-28 16:23 UTC passes (Christmas), as of 12-29 reports 12-28 missing |
| 2026-12-26 | First watchdog run on GitHub (run 51922326829, by hand) | All steps pass in 14 s; output: up to date through 2026-12-24 |
| 2026-12-07 | P-009 rules on Alpaca data for 2026-11-30 (read only) | No trade on the date: AVB, EA, EQR, KVUE, WBD. 99 targets (EA, WBD out; CSX in). 13,544 tradable US symbols; targets not tradable: AES, TECH; universe names not tradable: AES, AVB, EA, EQR, KVUE, PSKY, TECH, WBD |
| 2026-12-07 | P-009 tests | 4 new tests (`test_paper_live.py` 45, `test_paper_site.py` 21); full suite 184 pass, 15 skipped; site 31/31; mutants P19–P23 killed ([TESTING.md](TESTING.md), run 5). The Linux run was skipped (Docker not running); CI runs pandas 3 |
| 2026-12-07 | Site section with a synthetic ledger (scratch only, not committed), headless Chrome at 1400 px and 420 px | Both states render with no errors; nine sections numbered 01–09. Fixed: at 420 px the rebalance table was wider than its card, and the holdings card touched the chart above |

## Log

**2026-12-07 — Scheduled paper trading** (branch `feat/scheduled-trading`)
- `paper_trading/live.py`, `daily.py`, `ledger.py`; `cleaning.clean.clean_long` extracted for reuse.
- `.github/workflows/paper.yml`; CI builds `paper.json` from the `paper-ledger` branch.
- Site section 03, "Paper trading" ([SITE.md](SITE.md), S-015); later sections renumbered.
- 62 tests, mutation run 5 (18/18 after two tests were added).
- Found: the research panel lacks 39 of the 503 constituents, and Massive's split adjustment shows spin-offs as price drops (P-002).

**2026-12-07 — Names that stopped trading** (branch `fix/paper-untradable`)
- The first executed run had four buys rejected for names taken over or delisted (P-009). Fixed with two rules: rank only names that traded on the signal date, and hold untradable targets as cash.
- First dry run and first executed run recorded under Verification.

**2026-12-07 — Two scheduled runs per session** (branch `ci/paper-schedule`)
- The first scheduled run never started (P-010). The schedule moves to 22:47 UTC with a second run at 02:17 UTC.
- The PR #17 deployment and the fills of the first executed run recorded under Verification.
- 3 new tests (`test_paper_live.py` 47, `test_paper_site.py` 22); full suite 187 pass, 15 skipped; site 31/31; mutants P24–P27 killed, 27/27 with all rerun ([TESTING.md](TESTING.md), run 5).
- Run 3 completed the 2026-11-30 rebalance and found two gaps: the day's equity was not yet in Alpaca's history, so the second run moved to 02:17 UTC (P-010, later corrected); and the first attempt's fills were not tracked (P-011), fixed with `ledger.sent_orders`.

**2026-12-08 — A morning run, and no orders during the session** (branch `fix/paper-market-hours`)
- Alpaca adds a session's equity overnight, not at the 01:00 UTC label; P-010 corrected. A third run at 13:17 UTC records it.
- The 02:17 UTC run started eleven hours late, 75 minutes before the open. A run during the session now defers the rebalance (P-012).
- 11 new tests (`test_paper_live.py` 58); full suite 198 pass, 15 skipped; site 31/31; mutants P28–P30 killed, 30/30 with all rerun ([TESTING.md](TESTING.md), run 5).

**2026-12-11 — Bar queries end at noon** (branch `fix/paper-recent-data`)
- Run 8 failed: a bar query ending at 23:00 reached into the data plan's last 15 minutes (P-013). Queries now end at noon of the last day.
- 2 new tests (`test_paper_live.py` 60); the fake data client now refuses queries into the last 15 minutes. Full suite 200 pass, 15 skipped; mutant P31 killed ([TESTING.md](TESTING.md), run 5).

**2026-12-25 — Watchdog** (branch `chore/paper-watchdog`)
- `paper_trading/watchdog.py` and `.github/workflows/paper-watchdog.yml`: a daily check that the ledger holds the latest session; a failure notifies the maintainer through GitHub (P-014).
- 23 new tests (`test_paper_watchdog.py`); 7 planted bugs caught.
