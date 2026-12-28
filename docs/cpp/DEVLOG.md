# C++ Engine — Development Log

A dated record of what was built, how it was verified, and what comes next.
Newest entries at the top. Design rationale lives in [DECISIONS.md](DECISIONS.md); test inventory and
verification results in [TESTING.md](TESTING.md); performance numbers in
[BENCHMARKS.md](BENCHMARKS.md).

Entry template:

```
## YYYY-MM-DD — <short title>
**Stage:** <1–4>   **Branch:** <branch>   **Commit:** <hash>

### Done
### Verified
### Issues / learnings
### Next
```

---

## 2026-12-28 — Order records for a queue-position study
**Stage:** roadmap   **Branch:** feat/queue-study

### Done
- `orders_ahead` on both books: the orders in front of a resting order, front first, with their shares.
- `cpp/include/alphaloop/itch_queue.hpp`: `ExecutionCount` (pass 1: executions per instrument in market hours, the open and the close) and `QueueStudy<Book>` (pass 2: replays the day and writes one 104-byte `QueueRecord` per order that joins the best price on a chosen instrument inside the window). D-026.
- `cpp/tools/itch_queue.cpp`: both passes on one day file; writes `orders.bin.gz`, `stocks.csv` and `summary.json`.
- The stock directory (R) now decodes its issue classification and ETP flag, so `stocks.csv` tells exchange-traded products from common stocks.
- `queue_study/records.py`: reads the records with a fixed numpy dtype, in chunks.
- Tests: 2 for `orders_ahead`, 19 for the study, 9 in Python (layout, reader, end to end).

### Verified
- C++ 237/237 (Release, and ASan + UBSan with `-Werror`). Python 394 passed, 19 skipped (no local database). ruff and mypy clean.
- End to end on a synthetic day: the records read back as built; both books write byte-identical files.

### Issues / learnings
- **A test expectation was wrong, not the code.** A record's midpoint at its fill was expected without the order itself, but the order is still the best bid until the execution is applied.
- **A test environment wiped by the system.** The scratchpad virtual environment lost its packages to routine temp cleanup; rebuilt from `requirements*.txt`.
- **`build_kernel.sh` builds every target.** So CI's Python job has `itch_queue` without a new step; the test looks in `cpp/build-py` too.

### Next
- The first real day: time, memory and output size.

---

## 2026-12-25 — Several cores: the books split by instrument
**Stage:** roadmap   **Branch:** feat/parallel-replay

### Done
- `cpp/include/alphaloop/itch_sharded.hpp`: shard plans (balanced by message count, or locate % shards), `ShardedReplay` (one `itch::Replay` per shard, applied one thread per shard), `ShardPipeline` (decoding on the caller's thread, books on worker threads through bounded queues, emptied batches handed back for reuse), and `BookTrace`, a per-instrument hash of the top of the book after every message. D-025.
- `cpp/bench/itch_parallel.cpp`: counts per instrument, the whole day on one thread, books alone and the pipeline, each with `--verify` against the single-threaded replay. `scripts/itch_parallel_bench.py` runs the configurations in alternating rounds and summarizes.
- 16 tests (`ItchSharded/*`, `ShardPlan.*`, `BatchQueue.*`); a CMake option `ALPHALOOP_TSAN` and a new CI job that runs them under ThreadSanitizer.
- BENCHMARKS.md "On several cores".

### Verified
- C++ 216/216 (Apple Clang, Release); the new tests also under ThreadSanitizer, ASan + UBSan, and with GCC 13.3 on Ubuntu 24.04 (`-Werror`), in Docker.
- Planted bugs, each caught: a counter shared by the shard threads (ThreadSanitizer reports the race); messages routed to the wrong shard in the pipeline (the traces differ).
- On the real day: ten `--verify` runs matched the single-threaded replay on all 8,695 instruments. Every timed run consistent.

### Issues / learnings
- **An estimate that did not hold.** Before measuring, decoding was put at about 22 s of the 52 s day, from the pipeline's plateau. Measured alone it takes 16.3 s; the rest of the decoding thread's time went to routing and to batch memory allocated once per batch (5,500 batches of 3 MB). Reusing the batches made the pipeline about 6% faster; routing remains.
- **The peak of live orders cannot be split.** It depends on the interleaving between instruments, so the sharded replay leaves it out.
- **Background load on a laptop.** A browser tab and a macOS indexing process were using CPU before the second session; the tab was closed, the system process left running and recorded.

### Next
- Decoding on several threads (find message boundaries first, decode pieces in parallel) would lift the whole-day ceiling; not planned.

---

## 2026-12-23 — Linux x86-64 results
**Stage:** roadmap   **Branch:** feat/linux-bench-results

### Done
- Two runs of `bench-linux.yml` on GitHub-hosted runners: run 1 (AMD EPYC 7763, GCC), run 2 (Intel Xeon Platinum 8370C, GCC and Clang, each with and without huge pages). BENCHMARKS.md "On Linux x86-64"; D-024 results; one line in the README under the NASDAQ results.

### Verified
- Every run of every configuration consistent, 363,118,215 messages applied; C++ tests pass with GCC 13.3 and Clang 18.1; one trade checksum per run across implementations. Summaries recomputed locally from the downloaded artifacts with `scripts/linux_bench.py`.

### Issues / learnings
- **The ratio depends on the machine.** 3.1–3.4× on the x86 servers against 4.4–4.6× on the M1; the baseline is about as fast on both, `OrderBook` gains less. Compiler and page size were tested and ruled out as the cause.
- **Huge pages: 16–20% for both books** on a full day, without a code change.
- **The generated flow is not identical across platforms.** libc++ and libstdc++ implement the random distributions differently, so the same seed gives a different flow and checksum. Compare ratios across platforms, not checksums; the real day is the same input everywhere.
- **The runner's CPU is not fixed** (AMD in run 1, Intel in run 2), so each run records it and ratios are compared within a run.

### Next
- A generator that draws without the standard distributions would make the generated flow identical on every platform.

---

## 2026-12-23 — Linux benchmark: compiler and page-size configurations
**Stage:** roadmap   **Branch:** feat/linux-bench-configs

### Done
- `.github/workflows/bench-linux.yml`: new inputs `configs` (`gcc`, `clang`, `gcc-thp`, `clang-thp`) and `latency`. One build per compiler, tests on each; every round runs every configuration and both books in turn; a `-thp` run uses glibc's transparent huge pages and records `AnonHugePages` before and at peak. Results per configuration in their own folder. Steps run with `bash -eo pipefail`, so a benchmark that fails inside `| tee` fails the step. Method: D-024, Configurations.
- `scripts/linux_bench.py` also fails a run when a book or an implementation is missing, or when the two books ran a different number of rounds.

### Verified
- `tests/test_linux_bench.py` 11/11 (3 new); the 3 new checks each caught by a mutant.
- The workflow's shell steps run locally against stub binaries: configurations in their own folders, the huge-page variable reaching the `-thp` runs only, samples recorded; an inconsistent run, a crashing binary in a `-thp` run and one inside `| tee` each fail their step.

### Issues / learnings
- **The summary passed with a book missing.** The first local simulation, with one configuration's `MapOrderBook` runs absent, still printed "all runs consistent". The summary now requires both books, equal rounds and all three generated-flow implementations.

---

## 2026-12-22 — A Linux benchmark workflow
**Stage:** roadmap   **Branch:** feat/linux-bench

### Done
- D-024: a second platform, Linux x86-64 on a GitHub-hosted runner; Docker on the M1 rejected (arm64 or emulated).
- `.github/workflows/bench-linux.yml`, manual only: machine record, Release build with GCC and the C++ tests, `engine_bench` in three rounds, 30 January 2019 downloaded onto the runner, `itch_bench` with both books in three alternating rounds and one `--latency` run each, results uploaded as an artifact.
- `scripts/linux_bench.py` checks the runs and writes the summary (medians, ratio of medians, the same rule as BENCHMARKS.md).

### Verified
- `tests/test_linux_bench.py` 8/8; 8 mutants of the script, all caught (two survived the first tests: the fixtures had mean equal to median, and a bad latency run was not tested; fixtures and a test added).
- On the M1's own 30 January 2019 results (`itch_bench`, 2026-12-22 run) the script gives 4.37×, the figure in BENCHMARKS.md.
- The workflow parses; its shell steps pass `bash -n`; the server reports 4,764,426,091 bytes for the day, the size of the file processed in D-023.

### Next
- Merge, start the workflow, compare the runner's ratios with the M1's.

---

## 2026-12-22 — Twenty NASDAQ days
**Stage:** roadmap   **Branch:** feat/itch-more-days

### Done
- D-023 fixed the rule before any new day ran: every public TotalView-ITCH 5.0 day file of at most 13.1 GB, 20 of the 22 in NASDAQ's directory.
- `scripts/itch_days.py` downloads each day outside the repository, runs `itch_stats`, `itch_replay`, `itch_audit` (with `MapOrderBook` alongside) and `itch_bench` (three alternating runs per book), keeps the aggregate JSON under `data/itch/derived/days/` and deletes the file; it resumes where it stopped, and `--summary` prints the table.
- BENCHMARKS.md "Across twenty NASDAQ days"; D-023 results; site section 06 and README lead with the twenty days.

### Verified
- 20/20 days: structure checks, consistent replay, every book empty at the close, 0 differences in 3,300,266 hourly book comparisons; every tool run exit 0.
- 30 January 2019 reproduced the step 5 audit exactly.
- `OrderBook` 3.81–5.00× faster than `MapOrderBook` by day; executions first in the queue in market hours 99.604–99.931% by day.
- Site and export tests ([TESTING.md](TESTING.md), [../TESTING.md](../TESTING.md)).

### Issues / learnings
- **Below the best at halt reopenings.** 545 plain executions over the 20 days looked below the best. Traced on 15 May 2026: all are fills of a halt cross, reported after the trading state is back to T and before the fills of orders priced through the cross. The books agree; the audit's session rule is what counts them as market hours (D-023).
- **One day's ratio is a session's measurement.** The 30 January 2019 rerun gave 4.37× against 4.58× on 2026-12-18, with `OrderBook` unchanged and the baseline faster. The README and site now quote the range across days.
- **A failed day must clean up.** The first run left a failed day's 12.8 GB download in place; the disk filled and a process hung until a restart. The script now deletes a failed day's file and retries the server.

### Next
- Classify executions inside a halt cross's fill burst apart in `itch_audit`.

---

## 2026-12-19 — Real exchange data, step 7: the results on the site and in the README
**Stage:** roadmap   **Branch:** feat/itch-showcase

### Done
- Site section 06, "Real data": tiles (messages replayed, speed against the baseline on the day, executions first in the queue, book differences), the day's time by window size, latency by message type, the queue audit by session ([SITE.md](../SITE.md), S-016).
- `scripts/export_site_data.py` builds `site/data/itch.json` from BENCHMARKS.md and D-021/D-022, with a content check that allows whole-day aggregates only; CI fails if the committed file is stale.
- README: a highlight, a results table for the day, the commands for the three ITCH tools, and the roadmap item checked.

### Verified
- `tests/test_site_export.py` 51/51 (7 new); full Python suite 291 pass, 16 skipped (services not running); site tests 31/31; mutants on the new export code 8/8 ([TESTING.md](../TESTING.md), run 7).
- Headless Chrome at 1400 px and a 420 px mobile viewport: no errors, nothing past the viewport; three layout issues fixed on the way (SITE.md, Verification).

### Issues / learnings
- **Name what a figure counts.** 99.912% is of plain executions; executions at a stated price (crosses) are audited apart. The first draft of the README said "trades", which would claim more than was measured; the page and README now say executions and note the crosses.

### Next
- The ITCH roadmap item is complete.

---

## 2026-12-18 — Real exchange data, step 6: the books' speed on the real day
**Stage:** roadmap   **Branch:** feat/itch-bench

### Done
- `cpp/bench/itch_bench.cpp`: decodes the day in chunks of 2 million book messages, untimed, then applies each chunk to the books through the replay, timed, so the figures leave out reading and decompression. `--latency` times every message into histograms by message type; `--book`, `--window`, `--chunk`, `--json`. Each run ends with the replay's consistency checks.
- Measured `OrderBook` with windows of 256, 1,024, 2,048, 4,096 and 16,384 levels and `MapOrderBook`, three alternating runs each in two sessions, with latency runs at 1,024, 2,048 and 4,096 and for `MapOrderBook`; `engine_bench` on generated flow in the same session ([BENCHMARKS.md](BENCHMARKS.md#on-the-real-day-nasdaq-itch)).
- `OrderBook`'s default window: 4,096 → 1,024 levels (D-022).

### Verified
- The real day, books alone: `OrderBook` 31.2 s (11.65 M messages/s, 86 ns per message), `MapOrderBook` 142.9 s (2.54 M/s, 394 ns): **4.6×**. On generated flow in the same session the ratio is 4.1× (48.3 vs 11.9 M ops/s).
- Windows of 1,024 to 4,096 levels run within 2% of one another; at 1,024 the peak memory is 300–400 MB lower, and the slowest 0.1% and 0.01% of adds are 1.8× and 2.6× faster than at 4,096 (deletes 1.5× and 2.2×). At 1,024 `OrderBook` is faster than `MapOrderBook` for every message type up to p99.9, and at p99.99 for all but executions.
- Every one of the 24 timed runs and 4 latency runs is consistent (all 363,118,215 messages land, no order left).
- At the new default: Release and ASan + UBSan 200/200; the step 5 audit gives identical counts; generated flow within noise of the 4,096 build, same checksum. `itch_bench` under ASan + UBSan on the full day: consistent, no report.

### Issues / learnings
- **An apparent optimum was noise.** Session 1 put 1,024 at 31.17 s and 4,096 at 31.64 s, suggesting a minimum near 2,048. Session 2 with all three alternating put them within 2%, less than one window's own spread: flat, not a minimum.
- **The tail named its cause once two windows were compared.** At 4,096 the slowest 0.01% was slower than the baseline's. A window move and a side's first allocation could both explain it; 1,024 moves ten times as often and allocates a quarter as much, and its tail is the shortest, so it is the allocation.
- **The 2026-12-16 slowdown was the machine.** Generated flow ran 40% slower for every book that day; after a restart it is back at the 2026-12-05 figure.
- **Measure on a quiet machine, or measure the noise.** A first trial run on battery, with the machine swapping, took 47.7 s for the books and 236 s overall; on AC power the same work took 31–35 s and 50–57 s. Runs alternate between configurations so that a disturbance affects all of them, and the spread is reported with each median.

### Next
- Step 7: the results on the site and in the README.

---

## 2026-12-17 — Real exchange data, step 5: auditing the rebuilt books
**Stage:** roadmap   **Branch:** feat/itch-book-checks

### Done
- `cpp/include/alphaloop/itch_audit.hpp`: `Audit<Book>` replays the day and, before each execution, asks the rebuilt book where the executed order stands (first at the best, behind others at the best, below the best), by session; times crossed and locked touches; follows the orders that executions pass over (D-021).
- `cpp/tools/itch_audit.cpp`: runs the audit on a day, with `MapOrderBook` alongside and every book's full depth compared every hour; `--replace-keeps-place` tests the other replace rule; `--exceptions-csv` lists exceptions locally.
- Both books: `order_info(id)`, `front(side)`, `rename(old, new)`. The replay: an optional replace rule that keeps the place when only the size shrinks.
- Tests: `ItchAudit/*` (9 × 2), 4 × 2 queue-operation cases, 1 × 2 replay case. Total 200.

### Verified
- Plain executions first in the queue at the best price: 100% of 43,728 before market hours, **99.912% of 7,998,757 during**, 99.956% of 54,510 after. None of the day's plain executions hit an order below the best.
- The 7,056 behind others trace to 1,140 orders passed over; 1,089 were executed next, 708 in the same nanosecond (the same match, reported after those behind them); 50 deleted; 2 attributed.
- No crossed or locked book before, during or after market hours; 7 crossed and 6 locked episodes during halts.
- `OrderBook` and `MapOrderBook` equal level by level at 21 checkpoints: 120,364 book comparisons, no difference.
- Release and ASan + UBSan 200/200; the full-day audit under the sanitizers (605 s, `OrderBook` only) gives the same figures with no report. Mutation run 10: 17/19, then 19/19 with one added test.

### Issues / learnings
- **A hypothesis tested and rejected.** The specification does not say whether a replace keeps the order's place. Keeping it when only the size shrinks made the queue match worse (7,577 executions behind others instead of 7,032), so the engine's rule, to the back, is the one the data supports.
- **Exceptions clustered in single matches.** 83% of the executions behind others share their nanosecond with another; following the passed-over orders showed most were filled in the same match and reported later. Counting executions alone would have suggested 7,000 priority breaks; following the orders showed about 200 not explained by the feed.
- **Two sanitized books do not fit in 8 GB.** The full-day audit under ASan with `MapOrderBook` alongside pushed the machine into swap (9.5 of 10 GB) and ran 45 minutes without finishing. The two books were already compared in Release, so the sanitized run audits `OrderBook` alone (605 s).
- **Two survivors pointed at untested details**: the exact same-nanosecond bucket and attribution through a replace. One added test covers both.

### Next
- Step 6: measure the books alone on the real day (without reading and decompression), `OrderBook` against `MapOrderBook` and against the generated flow, and choose the window size.

---

## 2026-12-17 — Real exchange data, step 4: replaying the whole day
**Stage:** roadmap   **Branch:** feat/itch-replay

### Done
- `cpp/include/alphaloop/itch_replay.hpp`: `Replay<Book>`, a handler for the ITCH decoder that keeps one book per instrument (by stock locate code) and applies the day as the feed reports it: add, execute, execute at a price, partial cancel, delete, replace. Messages that do not land are counted (D-020).
- `cpp/tools/itch_replay.cpp`: replays a whole day with `OrderBook` (`--window` sets its window) or `MapOrderBook` (`--book map`); checks the live-order count against the books every hour and at the end; `--symbols` prints a book's peak and its touch at 16:00; `--json` writes aggregates.
- `contains(id)` on both books, so the replay can tell an unknown order from a short one.
- Tests: `ItchReplay/*` (9 × 2) and `ItchReplayWindow` (1). Total 172.

### Verified
- The full day, five runs (`OrderBook` with 4,096- and 1,024-level windows, twice each, and `MapOrderBook`): 363,118,215 book messages applied, 0 that did not land, 21 hourly checks agree, 0 orders left at the end, identical counts in all five.
- Against the step 2 survey, which tracked orders with separate code: peak 1,742,866 live orders at 15:57:46, AAPL's peak 42,774, 8,695 books.
- At 16:00 the rebuilt AAPL book's touch was $165.24 / $165.27, around the day's published close of $165.25; MSFT's ask $106.38, its close.
- Time for the day including decompression: `OrderBook` 55–61 s (6.1–6.7 M messages/s), `MapOrderBook` 170 s; peak memory 613–954 MB vs 261 MB. The first run took 269 s with the file read cold from disk.
- Release and ASan + UBSan 172/172; the full day under the sanitizers (359 s) gives the same counts with no report. Mutation run 9: 15/15 killed.

### Issues / learnings
- **A window costs memory per book, not per order.** 17,389 sides × 4,096 levels × 16 bytes is about 1.1 GB if every side were allocated; the measured peak was 938–954 MB. A 1,024-level window used about a third less memory at the same speed, with ten times as many window moves (718,131 vs 69,714).
- **One cold run is not a measurement.** The first replay took 269 s, the next five 55–61 s: the first pass read 4.8 GB from disk. Timings are taken after a warm-up run; step 6 measures the books without the reader.
- **A mutant that does not compile is not a kill.** R15's first form left a parameter unused, which `-Werror` rejects; it was rewritten so that it compiles and then failed the tests.

### Next
- Step 5: deeper checks on the rebuilt books — executions at the best price and the front of the queue (price-time priority), crossed books outside the crosses, and both books equal at checkpoints through the day.

---

## 2026-12-16 — Real exchange data, step 3: book storage for real data
**Stage:** roadmap   **Branch:** feat/itch-book-storage

### Done
- `OrderBook` keeps each side's levels in a fixed window (4,096 by default) centred on the best price, with a bitmap of non-empty levels, and an ordered map for levels outside it (D-019). The window follows the best price; levels move between window and map. The window limit and its error are gone.
- Feed operations on `OrderBook`, `MapOrderBook` and the reference model: `add` (rest without matching), `reduce`, `replace`, and `depth`.
- `itch::level_index` / `itch::level_price`: exact price ↔ level mapping, $0.0001 below $1, a cent above; an off-grid price is an error.
- Tests: `FeedEvents/*` (12 × 2), `OrderBookWindow.*` rewritten (9), two differential scenarios (stub quotes with a drifting mid; feed-operation flow), full-depth comparison every 64 steps, 3 level-index tests. Total 153.

### Verified
- Release 153/153 with `-Werror`; ASan + UBSan 152/152 (before the last window test). Differential at 200,000 operations per seed: 14/14; under the sanitizers at 100,000: 46/46, no reports.
- Mutation run 8: 22/23 killed; the survivor (window placed with the best at its edge) gives correct books but moves the window on every tick, so a new test bounds the number of moves. 23/23 after it.
- Benchmark A/B against `main`, alternating builds: buffered `OrderBook` 29.61 vs 29.60 M ops/s, same trade checksum. No change on generated flow.
- Python 285/285 (unit; the site export reads BENCHMARKS.md and the C++ test count), site 31/31.

### Issues / learnings
- **A differential failure that was the test's fault.** The new scenarios failed identically for both books at one step. The harness had reused the id of an order that had already left the book as the id of a new order, so two orders shared an id, which the books' one-entry-per-id index cannot hold; from there the books and the reference model tracked different orders. A feed never issues an id twice, so the harness now reuses only ids of orders on the book (which add and replace must refuse).
- **Correctness tests cannot see a slow-but-right bug.** Mutant B5 put the moved window's best at its edge: every book stayed correct, but a creeping touch moved the window on every tick (1,016 times instead of at most 66). Only a test on the number of moves catches it.
- **A scenario whose book never stopped growing.** The first feed-operation mix (35% adds, 20% cancels) passed, but adds outran removals: about 9,000 resting orders after 200,000 steps, and the reference model, linear in the book, took a minute per run, so CI's sanitizer job (200,000 steps per seed) ran far longer than before. Rebalanced to 27% adds and 33% cancels: 50–100 orders, 0.6 s per run at 200,000 steps. A random test should keep its state bounded, or its cost grows with its length.
- **The benchmark machine was slower today** (about 40% below the 2026-12-05 figures for every implementation, `MapOrderBook` included), so old and new builds were run alternately in one session rather than compared with old rows.

### Next
- Step 4: replay the whole day, one book per instrument, and check the books against the feed itself.

---

## 2026-12-16 — Real exchange data, step 2: survey of the books
**Stage:** roadmap   **Branch:** feat/itch-book-survey

### Done
- `cpp/tools/itch_survey.cpp`: tracks every live order of the day and, per instrument and side, measures the price span over the day, the widest span resting at once, and the window the engine's growth rule would reach; sub-penny prices; live orders at the peak; distances from the best price; the memory the engine's arrays would take. Aggregates only.
- D-019: what the survey found, and the change to the book it leads to (step 3).

### Verified
- The feed is consistent before any book is built: 0 unknown order references in executions, cancels, deletes and replaces; 0 reused references; 0 executions or cancels larger than the order; 0 live orders at the end of the day.
- Peak 1,742,866 live orders (15:57:46); largest book AAPL, 42,774. 8,695 instruments had orders (17,389 sides).
- `itch_survey` builds with `-Werror`; the full day under ASan + UBSan (19 min) gives the same figures with no report. C++ suite unchanged, 117/117.

### Issues / learnings
- **The engine as it is cannot hold real books.** 6,185 of 17,389 sides would exceed the 4,194,304-level window, because stub quotes at $199,999.99 or below a cent rest beside orders near the market. Generated flow never had them.
- **Its next-best scan would stall.** When the best level empties, the engine walks level by level; 4,276 times the next best was more than a million levels away.
- **Nearly everything happens near the touch.** 99.43% of new orders are within 1,024 levels of their side's best, 99.99% within 65,536; 0.008% are more than a million away. A dense window near the touch with far prices kept apart fits this.
- **Prices at or above $1 are always whole cents** (0 exceptions in 191.9 million adds), so a level index of cents above $1 and 1/10,000 below is exact.

### Next
- Step 3: the new level storage (D-019) and the event operations the replay needs (add without matching, reduce, delete, replace), tested against `MapOrderBook` and the reference model.

---

## 2026-12-16 — Real exchange data, step 1: the ITCH reader
**Stage:** roadmap   **Branch:** feat/itch-parser

### Done
- `cpp/include/alphaloop/itch.hpp`: ITCH 5.0 decoding into structs, dispatched to a compile-time handler, and `StreamParser`, which frames a stream fed in chunks of any size. Strict: every message's length is checked against its type. D-018.
- `cpp/include/alphaloop/itch_file.hpp`, `cpp/src/itch_file.cpp`: reading a sample file, gzip decompressed as it is read (zlib, concatenated members, CRC and length checked).
- `cpp/tools/itch_stats.cpp`: counts by type and structure checks for a whole day; `--json` writes the aggregate counts, `--symbol` counts one instrument's messages.
- 22 GoogleTest cases (`Itch*`), total 117. CMake: library `alphaloop_itch` (needs zlib) and tool `itch_stats`.

### Verified
- The full day, 30 January 2019: 368,366,634 messages in 11,245,883,092 bytes, 8,713 instruments, 363,118,215 of them book messages (A F E C X D U). Every message has its type's length; the day opens at 03:03:59.687 with the start-of-messages event and closes at 20:05:00 with the end-of-messages event as its last message; system hours 04:00, market hours 09:30 to 16:00; no timestamp goes backwards; no stock message names an unknown locate code.
- The totals equal what three independent parsers report for this file; AAPL's 1,656,597 book messages equals what one reports.
- Read and parse: 18.6 s for the day, 19.8 M messages/s and 603 MB/s decompressed, 3 MB peak memory (Release, one thread, including decompression; the book is timed separately in step 6).
- Release 117/117 with `-Werror`; ASan + UBSan 117/117, and the full day under the sanitizers (120 s) with no report. Mutation run 7: 11/11 killed ([TESTING.md](TESTING.md)).

### Issues / learnings
- **The specification's tables do not survive text extraction.** Several rows were split, which gave wrong lengths for five types (D, L, J, h, I). The lengths in the code are the tables' field offsets plus lengths, and the real day confirms them: every one of 368 million messages had its type's length.
- **A repeated directory entry is not an error.** One locate code (CFG-D, a preferred share) was sent again at 05:16 with the same symbol. The check now separates a re-sent entry from a locate code reassigned to another symbol, which would be an error.
- **The largest price on the book is $199,999.99**, a quote placed as far from the market as the format allows. Step 2 measures how far prices spread within each book, because the engine's tick-indexed levels have a limited window.

### Next
- Step 2: measure the books before changing the engine: price ranges per side, sub-dollar prices, resting orders at the peak, order reference range, and the memory one book per instrument would take.

---

## 2026-12-16 — Real exchange data, step 0: the data
**Stage:** roadmap   **Branch:** feat/itch-parser

### Done
- Chose NASDAQ's public TotalView-ITCH 5.0 sample for 30 January 2019 (D-017) and downloaded it to `data/itch/`, which is now gitignored, together with any file named like an ITCH sample.
- Read the ITCH 5.0 specification: big-endian integers, prices as integers with four implied decimals (largest 200,000.0000), nanosecond timestamps, and one stock locate code per instrument for the day. A book can be rebuilt from seven message types (add, add with MPID, executed, executed with price, cancel, delete, replace); trade, cross and broken-trade messages do not change the book.

### Verified
- Size: 4,764,426,091 bytes, as in the directory listing. The checksum file listed beside it returns 404, so it could not be used.
- `gzip -t` over the whole file: CRC-32 and length check pass (16 s).
- The decompressed stream starts as the specification says: a 2-byte big-endian length, then a 12-byte start-of-messages system event (`S`, code `O`), then 39-byte stock directory messages, the first for `A`.
- `git status --ignored` lists `data/itch/` as ignored; nothing from it can be staged.

### Issues / learnings
- The 2025–2026 sample files are 8–17 GB compressed, which is why an older day was chosen: the laptop has 29 GB free disk and 8 GB of memory. The day is read compressed as a stream, never uncompressed to disk.
- gzip stores the uncompressed size modulo 2^32, so `gzip -l` cannot give the true size of a file this large; the parser will count it.

### Next
- Step 1: a streaming ITCH parser in C++, tested on generated messages so CI needs no data file; message counts by type for the whole day.

---

## 2026-12-15 — Where the speed-up comes from (ablation)
**Stage:** roadmap   **Branch:** feat/speedup-ablation

### Done
- The kernel runs in variants: two-pass or running-sum windows, every day or month-ends only (`Variant`, `compute_signals`, `select_positions`, `sweep_timed`); bound as `run_variant` and `sweep_timed`. Production unchanged. D-016.
- `backtest/vectorized.py`: the pipeline in vectorised numpy with the same variants, as the fair language comparison for C++; and `pandas_prefix_signals`, the reference with its rolling windows replaced by running sums, so each step of the chain changes one factor.
- `scripts/bench_ablation.py`: `grid` (agreement check, then 9 variants timed with per-stage times), `scaling` (signal time against window length) and `precision` (running-sum variance against exact arithmetic).
- Running sums stored day by day instead of stock by stock.
- 4 GoogleTest cases (`BacktestVariants.*`), total 95; `tests/test_vectorized.py`, 77 cases.
- Site: the kernel section shows the steps, the window-method comparison and every variant timed; `sweep.json` carries the ablation and its check (`check_sweep_payload`), and its speed figures now come from the same run.

### Verified
- Every variant reproduces the reference on all 96 sets before timing: 0 differing picks, NAV within 3.7e-15.
- 270× split as 1.51× (running sums inside pandas) × 14.6× (pandas → numpy) × 3.83× (month-ends only) × 3.18× (numpy → C++). Against two-pass windows, running sums are 8.8–32×. [BENCHMARKS.md](BENCHMARKS.md#where-the-speed-up-comes-from-the-ablation)
- Day-major sums: bit-identical to the previous build on 96 sweep metrics, 96 signal vectors and 10,480 NAV points; C++ signal step 2.8–4.1× faster on a 2,520 × 500 panel.
- Release 95/95; ASan + UBSan 95/95. Mutation run 6: 6/6 C++ mutants, 8/8 numpy and 5/5 pandas mutants killed ([TESTING.md](TESTING.md)).

### Issues / learnings
- **The first speed-up changed three variables at once.** Comparing pandas with the finished kernel cannot say whether the language or the algorithm did the work. One factor at a time, the largest step is leaving pandas' per-date loops (14.6×), then month-ends only (3.8×) and C++ over vectorised numpy (3.2×).
- **The first chain still had a two-factor step.** Its first step went from pandas to numpy with running sums, changing the language and the window method together. A pandas variant with running sums now splits it: 1.51× from the window method, 14.6× from the language.
- **pandas' rolling windows were not the slow part.** They are incremental already. numpy with two-pass windows on every day is slower than pandas; what pandas loses is the per-date loops in the portfolio and NAV steps.
- **A cache-unfriendly layout hid behind a small panel.** On the in-sample panel the stock-by-stock running sums fit in cache. On a 2,520 × 500 panel, C++ became slower than numpy until the sums were stored day by day.
- **A mutant survived the first numpy tests.** Moving the first full window one day later changed nothing at month-ends on the random panels. A test now compares numpy signals with the reference on every day.

### Next
- Roadmap unchanged: real exchange data (ITCH replay).

---

## 2026-12-12 — Planned: real exchange data (ITCH replay)
**Stage:** roadmap   **Branch:** docs/roadmap-itch

### Done
- Added to the README roadmap, unchecked. No code yet.

### Next
- Data: a NASDAQ TotalView-ITCH 5.0 sample day, public for testing. It stays local and gitignored, like the WRDS data; only derived results (message counts, throughput, latency) are published.
- Parser: the binary, big-endian ITCH 5.0 messages (add, add with MPID, executed, executed with price, cancel, delete, replace), streamed rather than loaded whole.
- Book rebuild: ITCH reports the exchange's own matches, so the engine replays them instead of matching. This needs an apply-the-event path beside the matching path (add by order id, reduce, remove, replace), one book per stock locate code.
- Checks on the rebuilt books: no negative or unknown orders, no crossed book outside auctions, and the counts per message type against the parser's.
- Benchmarks: messages per second for a full day, and the per-message latency distribution, measured as in [BENCHMARKS.md](BENCHMARKS.md).

---

## 2026-12-06 — Backtest kernel in C++ (pybind11)
**Stage:** roadmap   **Branch:** feat/cpp-backtest-kernel

### Done
- `cpp/include/alphaloop/backtest.hpp`, `cpp/src/backtest.cpp`: the research pipeline in C++. Risk-adjusted momentum and the volatility filter, monthly equal-weight portfolios with the same cut-off rules, the daily NAV with drifting weights and turnover cost, the metrics, and a sweep over parameter sets. Design in D-015.
- `cpp/python/kernel_module.cpp`: pybind11 bindings (`backtest._kernel`), built by `scripts/build_kernel.sh`; `backtest/kernel.py` returns the same DataFrames as the Python functions.
- 20 GoogleTest cases (`cpp/tests/test_backtest.cpp`), total 91; 21 pytest cases comparing the kernel with the Python reference (`tests/test_kernel.py`).
- `scripts/sweep_backtest.py`: in-sample Sharpe for 96 parameter sets, and the site data (`site/data/sweep.json`) after checking every set against the reference. `scripts/bench_kernel.py`: the timing comparison.
- The reference now passes `pct_change(fill_method=None)` explicitly (D-015). No published result changed.
- CI: the Python job builds the kernel and requires its tests (`ALPHALOOP_REQUIRE_KERNEL=1`).
- Site section 04 with the sweep heatmap and the speed and agreement figures ([../SITE.md](../SITE.md)).

### Verified
- Release 91/91; ASan + UBSan 91/91 with no reports. In `ubuntu:24.04`: GCC 13.3 and Clang 18.1 `-Werror` and the sanitizer build pass; the Python module builds with GCC and passes `tests/test_kernel.py` under Python 3.12 and pandas 3.1.2.
- Against the reference on the real in-sample panel: all 96 sweep sets give identical picks (664 rebalances, 75,269 positions), NAV within 6.4e-16. The published in-sample and out-of-sample backtests are reproduced. [TESTING.md](TESTING.md#the-kernel-agrees-with-the-python-reference)
- 260× faster than the reference per parameter set (107 ms → 0.41 ms, median of 3 runs); the 96-set grid in 39 ms. [BENCHMARKS.md](BENCHMARKS.md#backtest-kernel-python-module)
- Mutation run 5: 12/12 mutants killed by GoogleTest and by the Python tests separately ([TESTING.md](TESTING.md)).

### Issues / learnings
- **A fused multiply-add changed one bit.** The first bit-for-bit quantile test failed by one unit in the last place: Clang on arm64 contracted `b − d × (1 − γ)` into an FMA, which rounds once where numpy rounds twice. A one-bit difference at a selection cut-off can flip a pick, so the kernel is now compiled with `-ffp-contract=off`.
- **pandas 3 changes two defaults the reference relied on.** `pct_change()` no longer carries prices forward over gaps, and dates are stored in microseconds instead of nanoseconds. CI installs pandas 3. The first is now explicit in the reference; the second only affected how a test compared dates.
- **The first port was only 12× faster.** The same algorithm in C++ helped less than expected because the reference's main cost is the work it does, not the language: rolling windows for all 375 days, read once a month. Computing month-end signals from running sums gave the rest.
- **Mutation testing found dead code.** A rule zeroing the first day's return of a sliced panel survived every test because it could never matter: nothing is held before the first rebalance. Removed. It also showed three mutants caught only from Python; C++ tests now cover quantile rounding and cut-off ties directly.

### Next
- Roadmap: factor attribution (SPY comparison and a Fama-French regression), with an attribution panel on the site.

---

## 2026-12-06 — The engine in the browser (WebAssembly)
**Stage:** site   **Branch:** feat/site-orderbook-wasm

### Done
- `cpp/wasm/`: a session layer around `OrderBook` (input checks, order ids, a shadow record of resting orders for the depth ladder), an in-browser speed test on the benchmark's flow, and embind bindings. Design in D-014.
- `scripts/build_wasm.sh` compiles the unchanged engine sources plus the bindings with Emscripten 4.0.10 (`-O3 -Werror`), using the pinned Docker image when `em++` is not installed. Output: 48 KB JavaScript + 70 KB WebAssembly.
- 11 GoogleTest cases for the session and speed test (`cpp/tests/test_book_session.cpp`), so the code shipped to the browser runs in every CI build, sanitizers included. Total 71.
- The live order book section on the site; details in [../SITE.md](../SITE.md).

### Verified
- Release 71/71; ASan + UBSan 71/71 with no reports; GCC 14 `-Werror` with ASan/UBSan builds the new headers cleanly and passes a 20,000-step consistency run.
- Native (Apple Clang) and WebAssembly builds produce identical trades on `engine_bench`'s workload: checksum 25,677,870 over 2M operations, the same as `engine_bench` itself. The site tests pin the 50,000-op value (640,169). [TESTING.md](TESTING.md#native-and-webassembly-builds-agree)
- Mutation run 4: 7/7 session mutants killed ([TESTING.md](TESTING.md)).
- On GitHub: the GCC, Clang and sanitizer jobs pass with the new tests, and the Site job builds the module with the pinned Emscripten image and passes the tests against it (CI runs 47627059440 on PR #7 and 47627393028 on `main`). The deployed page produces the native checksum.
- Native vs WebAssembly on the same machine, interleaved: the optimized book in WebAssembly reached about 88% of native throughput, and the baseline ran faster than native (likely the allocator; not profiled). Recorded in [BENCHMARKS.md](BENCHMARKS.md#in-the-browser-webassembly).

### Issues / learnings
- **A 32-bit overflow in the benchmark generator.** `FlowGenerator` summed resting-order depth in a `size_t`, which is 32 bits in WebAssembly. Over 2M operations at ~2,500 orders the sum overflows, and the reported mean depth was 420 instead of 2,555. Native builds are 64-bit, so it never showed. The sum is now `std::uint64_t`. Only the depth statistic was affected, not the flow or the timings.
- **The first speed test did not run the benchmark's exact flow.** Its warm-up was a quarter of the timed operations, not `engine_bench`'s 200,000. It now uses the benchmark defaults, so the browser and `engine_bench` produce the same checksum.
- **GCC's random flow differs from Clang's.** The `std::` distributions are specified statistically, not bit for bit, and libstdc++ and libc++ implement them differently. Same seed, different flow (checksum 25,628,604 vs 25,677,870 over 2M operations). Both books still agree within each build, which is what the benchmark smoke run checks. A checksum can only be pinned across builds that share a standard library: native Apple Clang and Emscripten both use libc++.
- **The simulated flow drained the book.** With a fixed cancel rate, the demo book fell from 60 resting orders to about 10 within 20,000 operations. Scaling the cancel probability with depth, as the benchmark generator does, holds it at 54–85.
- **The mutation harness repeated a known mistake.** Run 1 had already found that `make` misses a source rewritten within the same second as the previous build. Here the first pass skipped the pause and tested one mutant against the previous mutant's binary. Spotted because two different bugs failed the identical test; rerun with the pause.

### Next
- Site PR 3: README "Live Demo" button and a demo GIF.
- Roadmap: C++ backtest kernel via pybind11, checked against the Python reference.

---

## 2026-12-05 — Continuous integration
**Stage:** 4   **Branch:** ci/github-actions

### Done
- GitHub Actions workflow (`.github/workflows/ci.yml`): C++ Release builds with GCC and Clang, a Clang ASan + UBSan build, and the Python test suite against PostgreSQL and Redis. Design in D-013; job details in [../TESTING.md](../TESTING.md).
- CMake: new `ALPHALOOP_WERROR` option (on in CI only). The sanitizer build now aborts on the first UBSan report (`-fno-sanitize-recover=all`).
- `engine_bench` exits with an error when implementations produce different trade checksums, so a CI smoke run can catch a divergence.
- Python: 51 pytest cases covering the leakage guards, signal causality, portfolio construction, backtest accounting, order planning and replay, the rate limiter, and the database writers ([../TESTING.md](../TESTING.md)).

### Verified
- CI jobs reproduced locally before the first push:
  - `ubuntu:24.04` container: GCC 13.3 and Clang 18.1 with `-Werror`, 60/60 each; ASan + UBSan, 60/60.
  - `python:3.11-slim` container: 51/51 against PostgreSQL 16 and Redis 7.
- Python mutation testing: 13/13 planted bugs killed.
- On GitHub's runners (x86-64), all four jobs pass: run 47523900373 on PR #4, and run 47524092263 on `main` after the merge.

### Issues / learnings
- **The first run against a real database found a production bug.** The audit table's `status` column (16 characters) was too short for two replay outcomes. A replay that reached either one lost its whole audit write, so orders it had already resubmitted could be submitted again on the next replay. Fixed, with an in-place migration for existing databases. Full write-up in [../TESTING.md](../TESTING.md).
- UBSan's default only prints a report and keeps going. Locally the reports were checked by reading the output; CI needs the run to fail.
- The local `.venv` is partly evicted to iCloud and cannot be copied. Containers for local CI runs are fed exactly the files git tracks.

### Next
- Push the branch and confirm all four CI jobs pass on GitHub's runners. Done; see Verified.
- Roadmap: C++ backtest kernel exposed to Python via pybind11, checked against the Python engine by the new tests.

---

## 2026-12-05 — Stage 3: benchmark harness and optimized order book
**Stage:** 3   **Branch:** feat/cpp-benchmarks

### Done
- Kept the stage-1 book as `MapOrderBook` and made `Matching` and `Differential` typed suites that run on both books (D-008).
- Benchmark harness: `cpp/bench/order_flow.hpp` (pre-generated synthetic order flow at steady-state depth) and `cpp/bench/bench_main.cpp` (`engine_bench`: throughput, p50 / p99 / p99.9 overall and per operation type, trade checksum). Methodology in D-012.
- Recorded the baseline and a profile before changing any code, then optimized `OrderBook` in four measured steps, each chosen from the previous profile:
  - O1 — pooled nodes and an index-linked FIFO per level (D-009)
  - O2 — tick-indexed price-level array per side (D-009)
  - O3 — `FlatIdMap`, an open-addressing order-id index with backward-shift deletion (D-010)
  - O4 — `submit(order, trades&)` overload that writes into a caller-owned buffer (D-011)
- New tests: `OrderBookWindow.*`, `FlatIdMap.*`, `OrderBookApi.*`, and the WidePriceRange differential scenario. 25 → 60 tests.

### Results
| | Throughput | p99 | p99.9 |
|---|---:|---:|---:|
| `MapOrderBook` (baseline) | 11.5 M ops/s | 542 ns | 792 ns |
| `OrderBook`, buffered submit | **47.4 M ops/s** | **84 ns** | **125 ns** |

The allocator's share of the profile dropped from 61.2% to 0.0%. Per-step numbers are in [BENCHMARKS.md](BENCHMARKS.md).

### Verified
- 60/60 tests pass in Release and under ASan/UBSan (200,000 ops/seed).
- The `OrderBook` differential soak ran 1,000,000 ops/seed × 17 seeds: 17M operations and 9.3M trades, every step identical to the oracle.
- Mutation testing on the new code killed 14/14 mutants in two runs ([TESTING.md](TESTING.md), run 3).
- Every implementation produces the same benchmark checksum (25,677,870).

### Issues / learnings
- **The first benchmark measured an empty book.** Cancels hit live orders at a fixed rate, so the book drained from 10,000 orders to 5 during the run, so the early numbers described a near-empty book, not a realistic one. Making cancels depth-proportional and adding a warm-up phase holds depth at 1,629–2,960. Those early numbers were discarded.
- **Profile first, then optimize.** Each step targeted the largest cost in the previous profile. After O3, the order book itself was fast, but 41.5% of the time went to allocating the returned trade vector, which was an API problem rather than a data-structure one.
- **New code needs new tests.** The tick window's growth path was never executed by the existing suites, whose price bands were ±20 ticks against a ±2,048-tick initial window. It is now covered by unit tests and the WidePriceRange scenario. Mutation testing confirmed both growth bugs (M6, M11) are caught.
- **An out-of-bounds read can pass or crash from run to run.** Mutant M11 failed on an assertion in one run and segfaulted in the other, which is why the sanitizer build is part of verification.
- **The clock limits what can be claimed.** At 41.67 ns resolution, cancel p50 reads 0 ns, and p99 for the returning API moves between 209 and 250 ns from session to session. Only throughput and the tail percentiles are compared.
- A scripted edit to the benchmark source failed its own check on one pattern and left the file unchanged. It was reapplied after all patterns were verified first.

### Next
- Stage 4: Python bindings (pybind11), CI on GitHub Actions (GCC and Clang, Release and sanitizer builds), and README updates with the benchmark results.

---

## 2026-12-05 — Stage 2: differential testing and mutation testing
**Stage:** 2   **Branch:** feat/cpp-orderbook

### Done
- Added `ReferenceBook` (`cpp/tests/reference_book.hpp`), a naive flat-vector oracle, and `cpp/tests/test_differential.cpp` with four seeded scenarios (balanced, cancel-heavy, market-heavy, deep queues). Design in D-007.
- Added `Matching.CancelReducesLevelVolumeWhenOthersRemain` after mutation testing exposed a gap.
- Created [TESTING.md](TESTING.md) as the single place for test inventory, verification runs and mutation results.

### Verified
- 1,000,000 ops/seed × 14 seeds (14M operations, 7.6M trades) in Release: every step identical to the oracle, max book depth 84.
- Full suite under ASan/UBSan at 200,000 ops/seed: 25/25 pass, no reports.
- Mutation testing: 8/8 planted bugs killed by the unit tests and by the differential test independently.

### Issues / learnings
- **The first fuzzer was too weak.** Cancels picked random ids, most already gone, so the book only grew (9,500 orders after 200k steps). Runs slowed down quadratically and the book looked nothing like a real one. Targeting live orders 40% of the time keeps depth stable.
- **A passing test proves little on its own.** Mutation testing showed the unit tests could not see a stale level total (M4) because every cancel test emptied its level.
- **Verify the measurement before trusting it.** The first mutation run reported false misses: the mutated file was saved in the same second as the previous build, so `make` skipped recompiling. The script now forces and checks the rebuild.
- A gtest `RecordProperty` call from a free function needs the `::testing::Test::` qualifier; one run used a stale binary after that compile error and its numbers were discarded.

### Next
- Stage 3: synthetic order-flow generator and a baseline benchmark of the current `std::map` / `std::list` book (throughput, p50 / p99 / p99.9 latency), recorded in BENCHMARKS.md before any optimization.

---

## 2026-12-05 — Stage-1 reference order book implemented
**Stage:** 1   **Branch:** feat/cpp-orderbook

### Done
- Implemented `OrderBook` (`cpp/src/order_book.cpp`, `order_book.hpp`): price-time priority matching for limit and market orders, partial fills on both sides, trades at the maker's price, and O(1) cancels through an order-id index. Data structures recorded in D-005.
- Zero-quantity orders are now rejected without touching the book (D-006); added `Matching.ZeroQuantityOrderIsIgnored`.

### Verified
- Release build (`-O3`, `-Wall -Wextra -Wpedantic`): no warnings; **20/20 tests pass**.
- Debug build with AddressSanitizer + UBSan (`-DALPHALOOP_SANITIZE=ON`, dir `cpp/build-asan`): **20/20 tests pass**, no sanitizer reports.

### Issues / learnings
- Bid and ask maps have different comparator types, so they cannot share one variable. Writing `match` as a template over the level type, and using the map's own `key_comp()` as the "crosses" test, removes the duplicated buy/sell logic.
- Iterator stability is the core correctness property: the cancel index stores `std::list` iterators, which stay valid only because list erasure never moves other nodes.
- The previous log entry miscounted the test suite; corrected there.

### Next
- Stage 2: randomized differential test against a deliberately simple reference model, run under the sanitizers.
- Stage 3: order-flow generator and baseline benchmark of this implementation, recorded in BENCHMARKS.md before any optimization.

---

## 2026-12-05 — Stage-1 matching spec (tests first)
**Stage:** 1   **Branch:** feat/cpp-orderbook

### Done
- Wrote `cpp/tests/test_matching.cpp`: 17 tests covering resting orders, price and time priority, partial fills on both sides, no trade-through, market orders, and cancels.
- Recorded the matching rules as decision D-004.

### Verified
- Suite builds. Against the empty skeleton: 4/19 pass, 15/19 fail — expected, matching is not implemented yet. (Corrected: an earlier version of this entry miscounted the tests as 18.)

### Next
- Implement `OrderBook` internals until all tests pass.

---

## 2026-12-05 — Project skeleton
**Stage:** 1   **Branch:** feat/cpp-orderbook

### Done
- Created `cpp/` with CMake build (C++17, `-Wall -Wextra -Wpedantic`, optional ASan/UBSan).
- Defined core types in `types.hpp`: integer-tick `Price`, `Quantity`, `OrderId`, `Side`, `OrderType`, `Order`, `Trade`.
- Declared the `OrderBook` public interface: `submit`, `cancel`, `best_bid`, `best_ask`, `volume_at`, `order_count`.
- Added GoogleTest (v1.15.2, fetched at configure time) with two smoke tests on an empty book.

### Verified
- Toolchain: Apple Clang 16, CMake 4.5.1 (installed via Homebrew), Apple M1.
- Clean configure and build; `ctest`: **2/2 tests passed**.

### Issues / learnings
- Homebrew built CMake from source on this macOS version (~10 min); no action needed, but worth knowing for a fresh machine.

### Next
- Implement the stage-1 reference book: price levels per side, FIFO queue per level, id index for cancels.
- Implement matching: limit and market orders, partial fills, trades at the maker's price.
