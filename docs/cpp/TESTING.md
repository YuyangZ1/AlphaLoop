# C++ Engine — Testing & Verification

What is tested, how to run it, and the recorded results of every verification
run worth keeping. Newest results at the top of each table.

## Test suites

| Suite | File | What it checks |
|---|---|---|
| `OrderBook.*` | `cpp/tests/test_order_book.cpp` | Smoke tests on an empty book |
| `Matching/*` | `cpp/tests/test_matching.cpp` | One hand-written case per matching rule (the stage-1 spec, D-004); typed, runs on both books |
| `Differential/*` | `cpp/tests/test_differential.cpp` | Random operation streams run against each book and a naive oracle (`cpp/tests/reference_book.hpp`); every step must agree (D-007); typed, runs on both books |
| `OrderBookWindow.*` | `cpp/tests/test_order_book_window.cpp` | `OrderBook`'s level storage (D-019), each case also run on `MapOrderBook`: invalid window sizes rejected; stub quotes millions of ticks from the market; any 64-bit price can rest; a sweep through window and map levels in price order; a drifting market that moves the window while old orders stay; levels exactly at the window's edges; volume and depth at empty and far prices; a creeping touch moves the window at most once per half window; 20,000 random near and far orders against `MapOrderBook` |
| `ItchAudit/*` | `cpp/tests/test_itch_audit.cpp` | The audit of the replay (D-021): an execution first at the best, behind others at the best (with how many ahead) or below the best (with how many levels); executions at a price kept apart; sessions from system events and trading actions; crossed and locked touches counted and timed, including one still open at the end; orders passed over followed to their next event, counted once, timed to the nanosecond, attribution kept through a replace; only the first exceptions kept; typed, runs on both books |
| `ItchReplay/*` | `cpp/tests/test_itch_replay.cpp` | The day's replay (D-020): one book per instrument; crossing adds rest as the feed says; executions and cancels take shares in place; delete and full cancel remove the order; replace moves it and keeps its side; messages naming no order, another instrument's order, a used reference or an unknown side are counted and change nothing, and an over-execution is counted; sub-penny stub, cent and $199,999.99 prices share a book; the peak of live orders and its time; the directory names the books; typed, runs on both books. `ItchReplayWindow`: a 64-level window gives the same books as `MapOrderBook` under stub quotes and a moving touch |
| `ItchSharded/*` | `cpp/tests/test_itch_sharded.cpp` | The replay split across threads by instrument (D-025): random days with every message type and every kind of message that does not land, against the single-threaded replay, for 1, 2, 3, 4 and 8 shards and both plans: every instrument's top-of-book trace, message count and final depth, and the summed counts, routed on one thread, in parallel chunks of uneven size, and through the pipeline with batches of 1, 7 and 4,096; a framed byte stream through `StreamParser` into the pipeline; the trace changes when two messages of one instrument swap; typed, runs on both books. `ShardPlan`: locate % shards; largest first to the least-loaded shard, on a hand-worked case and on a skewed day. `BatchQueue`: 2,000 batches in order through a queue of one, across threads. CI runs these under ThreadSanitizer |
| `FeedEvents/*` | `cpp/tests/test_feed_events.cpp` | The operations an exchange feed replays (D-019): add rests without matching even when it crosses, and refuses a used id or zero quantity; reduce keeps time priority, removes the order at zero and takes no more than is left; replace moves the order to the back of the queue, even at the same price, keeps its side, and changes nothing when refused; depth is best first per side; `order_info` gives side, price, shares and orders ahead, and follows reduce, cancel and replace; `orders_ahead` lists the queue in front of an order, front first, through reduce and replace; `front` is the next order to trade; `rename` keeps the place in the queue; typed, runs on both books |
| `QueueStudy/*` | `cpp/tests/test_itch_queue.cpp` | The order records of the queue study (D-026): only chosen instruments, inside the window, at the best or better; shares, orders, age and attribution ahead of a joining order; a fill's record waits for its midpoints at +1, +10 and +60 s, each the book's state at that time; the close resolves quiet books and drops later targets; a one-sided book has no midpoint; part fills then a cancel; a replace ends the record and the new reference ages from the replace; the replay's counts are unchanged; typed, runs on both books. `ExecutionCount`: market-hours executions from the system events, ranking with ties to the lower locate. `QueueRecordLayout`: the record's byte offsets, which the Python reader (`tests/test_queue_records.py`) checks too |
| `FlatIdMap.*` | `cpp/tests/test_flat_id_map.cpp` | Order-id index edge cases, growth, and 500,000 random steps against `std::unordered_map` (D-010) |
| `OrderBookApi.*` | `cpp/tests/test_order_book_api.cpp` | Buffered submit clears its buffer; buffered and returning submit agree over 200,000 operations (D-011) |
| `BookSession.*` | `cpp/tests/test_book_session.cpp` | The browser demo's session layer (`cpp/wasm/book_session.hpp`, D-014): resting, crossing, partial fills, market sweeps, cancels, input validation, depth order and cap, and a shadow-vs-engine consistency check after every step of 3 × 20,000 random operations |
| `SpeedTest.*` | `cpp/tests/test_book_session.cpp` | The in-browser speed test runs both books on the benchmark flow and they produce the same trades |
| `Backtest*.*` | `cpp/tests/test_backtest.cpp` | The backtest kernel (D-015): input checks and returns (`BacktestPanel`); pandas-exact quantiles, including a value where numpy's interpolation rounds differently (`BacktestQuantile`); the signal against its formula, its warm-up, gaps, zero volatility, and no look-ahead into future or skipped prices (`BacktestSignal`); month-end rebalances, the volatility filter then the ranking, ties at the cut-off, the weight cap, the minimum universe and the rebalance window (`BacktestPositions`); NAV, drift and costs against a hand calculation, as in the Python tests (`BacktestRun`); metrics on a known NAV (`BacktestMetrics`); a sweep equals one run per parameter set (`BacktestSweep`); the ablation's variants (D-016): two-pass windows equal running sums on every day of a panel with gaps, every variant picks what production picks, every-day signals read the same rows, and the timed sweep equals the sweep (`BacktestVariants`) |
| `Itch*.*` | `cpp/tests/test_itch.cpp` | The ITCH 5.0 reader (D-018), on messages built byte by byte from the specification's tables, so no sample file is needed: big-endian fields, the 48-bit timestamp, every message length, each decoded type's fields (the stock directory's issue classification and ETP flag, the largest price and share count, 8-byte cross shares, symbols with inner spaces), unknown types and wrong lengths rejected (`ItchDecode`); a stream decodes the same whether fed whole, a byte at a time or in 200 random chunkings, a stream cut anywhere but a message boundary fails, impossible frame lengths fail, and an error names the message and byte (`ItchStream`); plain and gzip files in any chunk size, concatenated gzip members, a truncated or corrupt gzip file rejected, and a gzip day parsed end to end (`ItchFile`); price levels: $0.0001 below $1 and a cent above, exact both ways and in price order over 20,000 random prices, off-grid prices rejected (`ItchLevels`) |

Typed suites (D-008) run every case against `MapOrderBook` (stage-1 baseline)
and `OrderBook` (optimized). Total: **237 tests** — 2 smoke, 19 × 2 matching,
7 × 2 differential, 17 × 2 feed events, 9 window, 4 flat map, 2 API,
10 session, 1 speed test, 24 backtest kernel, 25 ITCH reader,
10 × 2 + 1 ITCH replay, 9 × 2 ITCH audit, 6 × 2 + 4 sharded replay,
8 × 2 + 3 queue study.

The kernel is also checked against the Python reference from Python
(`tests/test_kernel.py`, [../TESTING.md](../TESTING.md)): the same picks and
daily NAV on random panels with gaps and on the real data.

### Differential scenarios

Each scenario runs several fixed seeds; failures report `seed=… step=…` so any
failure can be replayed exactly.

| Scenario | Seeds | Limit / market / cancel | Price band | Purpose |
|---|---|---|---|---|
| StubQuotesAndDrift | 61–63 | 30 / 8 / 12 %, plus add 20, reduce 10, replace 10 % | ±20 ticks around a mid that drifts; 2% of orders 10⁶–2×10⁹ ticks away | Stub quotes far from the market beside a moving touch, as in the real books (step 3, D-019) |
| FeedEventFlow | 51–53 | 10 / 5 / 33 %, plus add 27, reduce 15, replace 10 % | ±20 ticks | The operations a feed replays, mixed with matching orders; cancels keep pace with adds, so the book stays at about 50–100 orders (step 3) |
| BalancedFlow | 1–5 | 60 / 10 / 30 % | ±20 ticks | Frequent crossing, partial fills, cancels |
| CancelHeavyFlow | 11–13 | 45 / 5 / 50 % | ±20 ticks | Cancel-dominated flow, as in real books |
| MarketHeavyFlow | 21–23 | 55 / 30 / 15 % | ±20 ticks | Market orders sweeping several levels |
| DeepQueues | 31–33 | 65 / 10 / 25 % | ±3 ticks | Long FIFO queues; fills and cancels deep in a queue |
| WidePriceRange | 41–43 | 60 / 10 / 30 % | ±5,000 ticks | Prices beyond the initial ±2,048-tick window, so the window grows in both directions (added in stage 3) |

After **every** operation: trades (maker, taker, price, quantity), cancel
result, best bid, best ask and order count must match. Every 64 operations:
resting volume on both sides — at every price in the band when the band is
±50 ticks or less, otherwise at 64 random prices in the band — and the full
depth of both sides, level by level. Add and replace now and then reuse the id
of an order on the book, which both must refuse; never the id of an order that
has left the book, as a feed never issues an id twice.

These suites also run on every push and pull request in GitHub Actions (GCC
and Clang, plus a sanitizer build); see D-013 and [../TESTING.md](../TESTING.md).

## How to run

```bash
cd cpp
cmake -S . -B build && cmake --build build -j
ctest --test-dir build --output-on-failure

# Longer fuzzing (default is 20,000 operations per seed)
ALPHALOOP_FUZZ_OPS=1000000 ./build/engine_tests --gtest_filter='Differential.*'

# AddressSanitizer + UBSan (any report aborts the run)
cmake -S . -B build-asan -DCMAKE_BUILD_TYPE=Debug -DALPHALOOP_SANITIZE=ON
cmake --build build-asan -j && ./build-asan/engine_tests

# ThreadSanitizer, for the multi-threaded replay (cannot be combined with ASan)
cmake -S . -B build-tsan -DCMAKE_BUILD_TYPE=Debug -DALPHALOOP_TSAN=ON -DALPHALOOP_BUILD_BENCH=OFF
cmake --build build-tsan -j --target engine_tests
TSAN_OPTIONS=halt_on_error=1 ./build-tsan/engine_tests --gtest_filter='ItchSharded*:ShardPlan*:BatchQueue*'
```

## Verification runs

| Date | Commit | Build | Ops / seed | Seeds | Result | Trades checked | Max book depth | Time |
|---|---|---|---:|---:|---|---:|---:|---:|
| 2026-12-28 | `feat/queue-study` (uncommitted) | Apple Clang 16 Release; Debug with ASan + UBSan and `-Werror`; `scripts/build_kernel.sh` (Release, `-Werror`, every target); Python 3.13 | 20,000 | 23 per book | 237/237 in both builds; the end-to-end Python test runs `itch_queue` on a synthetic day and reads the records back; `--book opt` and `--book map` write byte-identical records; the test skips without the tool and fails without it when `ALPHALOOP_REQUIRE_KERNEL=1`. GCC not run locally (Docker not running); left to CI | — | — | — |
| 2026-12-25 | `feat/parallel-replay` (uncommitted) | Apple Clang 16 Release; Debug with ThreadSanitizer; Debug with ASan + UBSan; GCC 13.3 Release `-Werror` on Ubuntu 24.04 (Docker); `itch_parallel` on 30 January 2019 | 20,000 | 23 per book | 216/216; the 16 sharded-replay tests pass under ThreadSanitizer, ASan + UBSan and GCC; two planted bugs caught (a counter shared by the shard threads: ThreadSanitizer reports the race; messages routed to the wrong shard: traces differ). Ten `--verify` runs on the real day (2, 4, 8 shards; both plans; both books; books alone and pipeline) match the single-threaded replay on all 8,695 instruments | — | — | ThreadSanitizer suite 90 s |
| 2026-12-23 | 76829f4 (`bench-linux.yml`, run 51271386337) | Linux x86-64, Intel Xeon Platinum 8370C: Release with GCC 13.3 and with Clang 18.1, each with and without transparent huge pages; `ctest`, `engine_bench` (3 rounds) and `itch_bench` on 30 January 2019 (3 alternating rounds per book and configuration) | 20,000 | 23 per book | Tests pass with both compilers; every `itch_bench` run consistent, 363,118,215 messages applied, 0 orders left; one trade checksum across implementations | — | 1,742,866 live orders | books alone 40–174 s per run |
| 2026-12-23 | 1b5bc6b (`bench-linux.yml`, run 51260884674) | Linux x86-64, AMD EPYC 7763: Release with GCC 13.3; `ctest`, `engine_bench` (3 rounds), `itch_bench` (3 alternating rounds per book, one `--latency` run each) | 20,000 | 23 per book | Tests pass; every `itch_bench` run consistent, 363,118,215 messages applied, 0 orders left; one trade checksum across implementations | — | 1,742,866 live orders | books alone 55–204 s per run (latency runs included) |
| 2026-12-20 to 22 | feat/itch-more-days (uncommitted) | Release, default window 1,024: `itch_stats`, `itch_replay`, `itch_audit` with `MapOrderBook` alongside and `itch_bench` (3 runs per book) on 20 NASDAQ days (D-023) | — | — | Every day: structure checks pass, replay consistent (0 messages that did not land, 0 hourly mismatches, every book empty), 0 differences in 3,300,266 book comparisons; every run exit 0 | 223,123,980 plain executions in market hours | 5,496,756 live orders | 24–140 s per bench run |
| 2026-12-18 | bench (uncommitted) | Release, default window 1,024, `itch_audit` on the full day with `MapOrderBook` alongside | — | — | Every count identical to the 4,096-level run (D-021 figures); both books equal at 21 checkpoints (120,364 comparisons) | 8,096,995 plain executions | 1,742,866 live orders | 231 s |
| 2026-12-18 | bench (uncommitted) | Debug + ASan/UBSan, `itch_bench --latency` on the full day | — | — | Consistent, no sanitizer reports | — | 1,742,866 live orders | 538 s |
| 2026-12-18 | bench (uncommitted) | Release, `itch_bench` on the full day: 28 runs over 6 configurations | — | — | All consistent: 363,118,215 messages applied, none that did not land, 0 orders left | — | 1,742,866 live orders | 50–171 s |
| 2026-12-18 | bench (uncommitted) | Debug + ASan/UBSan (fatal), default window 1,024 | 20,000 | 23 per book | 200/200 pass, no sanitizer reports | — | — | 17 s |
| 2026-12-18 | bench (uncommitted) | Release `-O3`, Apple Clang 16, `-Werror`, default window 1,024 | 20,000 | 23 per book | 200/200 pass | — | — | — |
| 2026-12-17 | audit (uncommitted) | Release, `itch_audit` on the full day, with `MapOrderBook` alongside | — | — | Plain executions first at the best: 100% before, 99.912% during, 99.956% after market hours; none below the best; no crossed or locked book while trading; both books equal at 21 checkpoints (120,364 comparisons); 0 messages that did not land (D-021) | 8,096,995 plain executions | 1,742,866 live orders | 258 s |
| 2026-12-17 | audit (uncommitted) | Debug + ASan/UBSan, `itch_audit --no-shadow` on the full day | — | — | Same audit figures as Release, no sanitizer reports. With `MapOrderBook` alongside, the sanitized run outgrew the 8 GB machine and swapped; it was stopped after 45 min, as the two books were already compared in Release and both pass the suite under the sanitizers | — | 1,742,866 live orders | 605 s |
| 2026-12-17 | audit (uncommitted) | Debug + ASan/UBSan (fatal) | 20,000 | 23 per book | 200/200 pass, no sanitizer reports | — | — | — |
| 2026-12-17 | audit (uncommitted) | Release `-O3`, Apple Clang 16, `-Werror` | 20,000 | 23 per book | 200/200 pass | — | — | — |
| 2026-12-17 | replay (uncommitted) | Release, `itch_replay` on the full 30 January 2019 day: `OrderBook` with 4,096- and 1,024-level windows (two runs each) and `MapOrderBook` | — | — | Consistent in all five: 363,118,215 book messages applied, 0 that did not land, 21 hourly live-order checks agree, 0 orders left; peak 1,742,866 live orders at 15:57:46 and AAPL 42,774, as in the step 2 survey; identical counts across books and windows | — | 1,742,866 live orders | 55–170 s |
| 2026-12-17 | replay (uncommitted) | Debug + ASan/UBSan, `itch_replay` on the full day | — | — | Same counts as Release, consistent, no sanitizer reports | — | 1,742,866 live orders | 359 s |
| 2026-12-17 | replay (uncommitted) | Debug + ASan/UBSan (fatal) | 20,000 | 23 per book | 172/172 pass, no sanitizer reports | — | — | — |
| 2026-12-17 | replay (uncommitted) | Release `-O3`, Apple Clang 16, `-Werror` | 20,000 | 23 per book | 172/172 pass | — | — | — |
| 2026-12-16 | book storage (uncommitted) | Debug + ASan/UBSan (fatal), `Differential`, `OrderBookWindow`, `FeedEvents` | 100,000 | 23 per book | 46/46 pass, no sanitizer reports | — | — | 517 s |
| 2026-12-16 | book storage (uncommitted) | Release `-O3`, `Differential` | 200,000 | 23 per book | 14/14 pass | — | — | 131 s |
| 2026-12-16 | book storage (uncommitted) | Debug + ASan/UBSan (fatal) | 20,000 | 23 per book | 152/152 pass, no sanitizer reports (before the last window test was added) | — | — | 45 s |
| 2026-12-16 | book storage (uncommitted) | Release `-O3`, Apple Clang 16, `-Werror` | 20,000 | 23 per book | 153/153 pass | — | — | — |
| 2026-12-16 | book survey (uncommitted) | Debug + ASan/UBSan, `itch_survey` on the full 30 January 2019 day | — | — | Same figures as Release, no sanitizer reports; 0 unknown references, 0 reused references, 0 over-fills | — | — | 19 min |
| 2026-12-16 | ITCH reader (uncommitted) | Release `-O3`, Apple Clang 16, `-Werror` | 20,000 | 17 per book | 117/117 pass | — | — | — |
| 2026-12-16 | ITCH reader (uncommitted) | Debug + ASan/UBSan (fatal) | 20,000 | 17 per book | 117/117 pass, no sanitizer reports | — | — | — |
| 2026-12-16 | ITCH reader (uncommitted) | Debug + ASan/UBSan, `itch_stats` on the full 30 January 2019 day | — | — | 368,366,634 messages, all structure checks pass, no sanitizer reports | — | — | 120 s |
| 2026-12-16 | ITCH reader (uncommitted) | Release, `itch_stats` on the full day, against published counts | — | — | 368,366,634 messages and 11,245,883,092 bytes, as three other parsers report; AAPL 1,656,597 book messages, as one reports | — | — | 19 s |
| 2026-12-15 | ablation (uncommitted) | Release `-O3`, Apple Clang 16 | 20,000 | 17 per book | 95/95 pass | — | — | — |
| 2026-12-15 | ablation (uncommitted) | Debug + ASan/UBSan (fatal) | 20,000 | 17 per book | 95/95 pass, no sanitizer reports | — | — | — |
| 2026-12-15 | ablation, day-major running sums (uncommitted) | Release, against a build of `main` | — | — | Bit-identical on 96 sweep metrics, 96 signal vectors, 10,480 NAV points | — | — | — |
| 2026-12-06 | backtest kernel (uncommitted) | Release `-O3`, Apple Clang 16 | 20,000 | 17 per book | 91/91 pass | — | — | — |
| 2026-12-06 | backtest kernel (uncommitted) | Debug + ASan/UBSan (fatal) | 20,000 | 17 per book | 91/91 pass, no sanitizer reports | — | — | — |
| 2026-12-06 | backtest kernel (uncommitted) | `ubuntu:24.04`, GCC 13.3 and Clang 18.1, Release, `-Werror` | 20,000 | 17 per book | 90/90 pass with each compiler (before the tie test was added) | — | — | — |
| 2026-12-06 | backtest kernel (uncommitted) | `ubuntu:24.04`, Clang 18.1, Debug + ASan/UBSan (fatal) | 20,000 | 17 per book | 90/90 pass | — | — | — |
| 2026-12-06 | backtest kernel (uncommitted) | `ubuntu:24.04`, GCC 13.3, Python module (`-Werror`), Python 3.12, pandas 3.1.2 | — | — | Clean build; `tests/test_kernel.py` 19 pass, 2 skipped (no research data in the container) | — | — | — |
| 2026-12-06 | live order book (uncommitted) | Release `-O3`, Apple Clang 16 | 20,000 | 17 per book | 71/71 pass | — | — | — |
| 2026-12-06 | live order book (uncommitted) | Debug + ASan/UBSan (fatal) | 20,000 | 17 per book | 71/71 pass, no sanitizer reports | — | — | — |
| 2026-12-06 | live order book (uncommitted) | `gcc:14` container, `-Wall -Wextra -Wpedantic -Werror` + ASan/UBSan, session and speed-test headers | — | — | Clean build; 20,000-step consistency run and checksum agreement pass | — | — | — |
| 2026-12-06 | live order book (uncommitted) | Emscripten 4.0.10, `-O3 -Werror`, WebAssembly | — | — | Clean build; site tests 27/27 (9 against the module) | — | — | — |
| 2026-12-05 | CI setup (uncommitted) | `ubuntu:24.04`, GCC 13.3, Release, `-Werror` | 20,000 | 17 per book | 60/60 pass | — | — | — |
| 2026-12-05 | CI setup (uncommitted) | `ubuntu:24.04`, Clang 18.1, Release, `-Werror` | 20,000 | 17 per book | 60/60 pass | — | — | — |
| 2026-12-05 | CI setup (uncommitted) | `ubuntu:24.04`, Clang 18.1, Debug + ASan/UBSan (fatal) | 200,000 | 17 per book | 60/60 pass | — | — | — |
| 2026-12-05 | stage 3 (uncommitted) | Release `-O3`, `OrderBook` only | 1,000,000 | 17 | 5/5 scenarios pass | 9,296,491 | 84 | 6.4 s |
| 2026-12-05 | stage 3 (uncommitted) | Debug + ASan/UBSan | 200,000 | 17 per book | 60/60 pass, no sanitizer reports | — | — | — |
| 2026-12-05 | stage 3 (uncommitted) | Release `-O3` | 20,000 | 17 per book | 60/60 pass | — | — | — |
| 2026-12-05 | stage 2 (uncommitted) | Release `-O3` | 1,000,000 | 14 | 25/25 pass | 7,598,636 | 84 | 6.2 s |
| 2026-12-05 | stage 2 (uncommitted) | Release `-O3` | 200,000 | 14 | 25/25 pass | 1,518,496 | 76 | 1.2 s |
| 2026-12-05 | stage 2 (uncommitted) | Debug + ASan/UBSan | 200,000 | 14 | 25/25 pass, no sanitizer reports | — | — | — |
| 2026-12-05 | stage 2 (uncommitted) | Debug + ASan/UBSan | 20,000 | 14 | 25/25 pass, no sanitizer reports | — | — | — |
| 2026-12-05 | c1ff6b1 | Release + ASan/UBSan | — | — | 20/20 pass (unit tests only) | — | — | — |

## Native and WebAssembly builds agree

The WebAssembly module is compiled from the same engine sources. The speed
test uses `engine_bench`'s default workload (same prefill and warm-up), so the
browser runs exactly the native benchmark flow. To check that the shipped
build behaves like the native one, the flow (seed 42) was run through both and
the trade checksums compared:

| Build | Standard library | 50,000 ops | 200,000 ops | 2,000,000 ops |
|---|---|---:|---:|---:|
| Native, Apple Clang 16 (`engine_bench` and the speed test) | libc++ | 640,169 | 2,563,559 | 25,677,870 |
| WebAssembly, Emscripten 4.0.10, Node 22 | libc++ | 640,169 | 2,563,559 | 25,677,870 |
| Native, GCC 14 | libstdc++ | 628,223 | 2,528,078 | 25,628,604 |

In every build the baseline and the optimized book agree with each other. The
GCC flow differs because the C++ standard specifies what `std::` random
distributions produce statistically, not the exact sequence; libc++ and libstdc++
implement them differently. The two libc++ builds generate the same flow and
produce identical trades. `site/tests/orderbook-wasm.test.mjs` pins the 50,000-op
value, so a WebAssembly build that diverged from native would fail CI.

## The kernel agrees with the Python reference

On the real in-sample panel (375 days × 464 tickers), every set of the
96-point sweep grid was run through the kernel and the Python reference
(`scripts/sweep_backtest.py --export` repeats this before writing the site's
data):

| Check | Result |
|---|---|
| Rebalance dates, tickers and weights | Identical on all 664 rebalances (75,269 position rows) |
| Daily NAV | Largest relative difference 6.4e-16; 44 of 96 sets bit-identical |
| Sharpe ratio | Largest difference 2.1e-14 |
| Published in-sample backtest (`data/strategy/backtest_is.parquet`) | Reproduced: same picks, NAV within 2.2e-16 |
| Published out-of-sample backtest, rebalances and backtest restricted to the out-of-sample window as `strategy.run --oos` and `backtest.run --oos` do | Reproduced: same picks, NAV within 4.4e-16 |
| The ablation's 9 variants (pandas with running sums; numpy and C++, two-pass and running sums, every day and month-ends), all 96 sets | Identical picks; NAV within 3.7e-15 (2026-12-15) |

The first comparison differed in the last bit of one quantile, from a fused
multiply-add (D-015); the kernel source has been compiled with
`-ffp-contract=off` since.

## Mutation testing

A test suite is only useful if it fails when the code is wrong. Each mutant
below plants one realistic bug; the suite must fail on every one. Numbers are
failing test cases.

**Run 10 — 2026-12-17, the audit and the queue operations (198 tests)**

Mutants target `cpp/include/alphaloop/itch_audit.hpp`, the replay's
keep-place option, and `order_info`, `front` and `rename` in both books; run
against the whole suite, as in run 8.

| Mutant | Bug planted | Result |
|---|---|---|
| A1 | `OrderBook::order_info` counts the orders behind, not ahead | killed |
| A2 | `MapOrderBook::order_info` one place off | killed |
| A3 | `OrderBook::front` is the last in the queue | killed |
| A4 | `MapOrderBook::front` of asks is the last in the queue | killed |
| A5 | `OrderBook::rename` keeps the old id | killed |
| A6 | `MapOrderBook::rename` leaves the order's own id | killed |
| A7 | Any order at the best counts as first | killed |
| A8 | The distance below the best ignored | killed |
| A9 | Halts ignored | killed |
| A10 | Market hours never end | killed |
| A11 | A locked book counted as crossed | killed |
| A12 | An episode not ended when the touch changes | killed |
| A13 | Episodes still open at the end not closed | killed |
| A14 | A passed-over order counted each time it is passed | killed |
| A15 | "Same nanosecond" widened to one microsecond | **survived**, then killed by a new test |
| A16 | Attribution lost on a replace | **survived**, then killed by the same test |
| A17 | A same-size replace goes to the back under the keep-place rule | killed |
| A18 | An in-place replace keeps the old size | killed |
| A19 | In-place replaces not counted | killed |

**Score: 17/19 killed; 19/19 with the added test**
(`ItchAudit.PassedOverTimingIsExactAndAttributionSurvivesReplace`: an order
executed 500 ns after it was passed over, and an attributed order replaced
before it is passed over).

**Run 9 — 2026-12-17, the day's replay (172 tests)**

Mutants target `cpp/include/alphaloop/itch_replay.hpp` and the new `contains`
lookups of both books; run against the whole suite, as in run 8.

| Mutant | Bug planted | Result |
|---|---|---|
| R1 | Buy and sell swapped | killed |
| R2 | A rejected add still applied to the counts | killed |
| R3 | The peak's time moves on a tie | killed |
| R4 | An order removed by an execution or cancel stays in the live count | killed |
| R5 | An execution for more shares than left not counted | killed |
| R6 | A delete keeps the live count | killed |
| R7 | A replace of an unknown order counted as a reference clash | killed |
| R8 | An execution at a price counted as a plain execution | killed |
| R9 | Cancelled shares counted as executed | killed |
| R10 | An add rests at the raw price, not its level | killed |
| R11 | A replace rests one level off | killed |
| R12 | The orders on all books counted as books | killed |
| R13 | The directory names the wrong book | killed |
| R14 | `OrderBook`'s id lookup finds every id | killed |
| R15 | `MapOrderBook`'s id lookup finds every id | killed (its first form did not compile under `-Werror` and was rewritten) |

**Score: 15/15 killed.**

**Run 8 — 2026-12-16, the book storage and feed operations (152 tests)**

Mutants target the new code in `cpp/src/order_book.cpp` and
`cpp/include/alphaloop/order_book.hpp` (window, bitmap, map, recentring, feed
operations, depth) and the level index in `cpp/include/alphaloop/itch.hpp`;
run against the whole suite. Each was built a second after the previous
write, and the run checked that the test binary was relinked. A run that did
not finish in 120 s counted as killed.

| Mutant | Bug planted | Result |
|---|---|---|
| B1 | The bid-side bitmap scan can return the slot it started from | killed |
| B2 | The bid-side scan stops at its first 64-level word | killed |
| B3 | The ask-side scan starts at its own slot | killed |
| B4 | The ask-side scan stops at its first word | killed |
| B5 | The moved window puts the new best at its edge, not its centre | **survived**, then killed by a new test |
| B6 | Moving the window leaves map levels it now covers in the map | killed (hang) |
| B7 | Levels the moved window no longer covers are dropped | killed |
| B8 | When the best empties and the next is in the map, the window does not follow | killed |
| B9 | An emptied far level stays in the map | killed |
| B10 | A new best outside the window does not move it | killed |
| B11 | A level filled in the window without its bit | killed |
| B12 | Reduce to zero keeps the order | killed |
| B13 | Reduce leaves the level's volume | killed |
| B14 | Replace keeps the old order | killed |
| B15 | Replace accepts a new id already on the book | killed |
| B16 | Add matches a crossing order instead of resting | killed |
| B17 | Depth skips the map's levels | killed |
| B18 | Depth lists far bids lowest first | killed |
| B19 | The window size check accepts sizes that are not powers of two | killed |
| B20 | The best far bid taken as the lowest | killed |
| B21 | The window one level short | killed |
| B22 | The level index accepts a price at or above $1 off the cent grid | killed |
| B23 | Level back to price off by one cent | killed |

**Score: 22/23 killed; 23/23 with the added test.** B5 gives correct books, only
slower: a touch creeping up one tick moved the window on every tick (1,016
moves for 2,000 orders instead of 66 at most). Correctness tests cannot see
that, so `OrderBookWindow.WindowMovesRarelyWhenTheTouchCreeps` now bounds the
number of moves, and fails on B5.
Rerun after `FeedEventFlow` was rebalanced (fewer adds, more cancels): 23/23
killed, B6 again by a hang.

**Run 7 — 2026-12-16, the ITCH reader (117 tests)**

Mutants target `cpp/include/alphaloop/itch.hpp` and `cpp/src/itch_file.cpp`;
run against `Itch*`. Each was built a second after the previous write, and the
run checked that the test binary was relinked.

| Mutant | Bug planted | Result |
|---|---|---|
| I1 | The 48-bit timestamp's high half shifted by 24 instead of 32 | killed |
| I2 | Add-order price read four bytes early | killed |
| I3 | Cross-trade shares read as 4 bytes instead of 8 | killed |
| I4 | Printable flag inverted | killed |
| I5 | Delete message length 20 instead of 19 | killed |
| I6 | A frame carried over between chunks takes the whole next chunk | killed |
| I7 | A stream ending inside a length prefix accepted | killed |
| I8 | The framing loop stops one byte early | killed |
| I9 | Replace reads the new reference as the old one | killed |
| I10 | A second gzip member not read | killed |
| I11 | A truncated gzip file accepted | killed |

**Score: 11/11 killed.**

**Run 6 — 2026-12-15, the ablation's variants (95 tests)**

Mutants target the new code in `cpp/src/backtest.cpp`: the two-pass
functions, the every-day path and the day-major running sums. Each was built
as the test binary and the Python module a second after the previous write,
and the run checked that both were relinked; then `ctest` and
`tests/test_vectorized.py` plus `tests/test_kernel.py`.

| Mutant | Bug planted | GoogleTest | Python |
|---|---|---|---|
| V1 | Two-pass momentum window opens a day late | killed | survived |
| V2 | Two-pass filter window opens a day late | killed | survived |
| V3 | Two-pass volatility reads one day late | killed | killed |
| V4 | Every-day path copies the wrong row | killed | killed |
| V5 | Day-major window ends one day early | killed | killed |
| V6 | Running sums read with the old row stride | killed | killed |

**Score: 6/6 killed.** V1 and V2 change only the first day a window is full;
`DirectWindowsEqualRunningSums` checks every day of the panel and catches
them, while the Python tests of the C++ variants compare month-ends. The same
bug in the numpy version first survived its suite and led to a new test
(see [../TESTING.md](../TESTING.md), run 6).

**Run 5 — 2026-12-06, backtest kernel (91 tests)**

Mutants target `cpp/src/backtest.cpp`. Each was built twice, as the test
binary and as the Python module, and run against `Backtest*` and against
`tests/test_kernel.py`; each waits a second after the previous build (Run 1).

| Mutant | Bug planted | GoogleTest | Python (`test_kernel.py`) |
|---|---|---|---|
| K1 | Quantile always interpolates from the lower value | killed (1): LinearInterpolationLikePandas | killed (1): quantile bit for bit |
| K2 | Volatility filter keeps names at the cut-off (`<=`) | killed (1): CutoffTiesFollowTheReference | killed (1) |
| K3 | Ranking drops names tied with the cut-off (`>`) | killed (1): CutoffTiesFollowTheReference | killed (2) |
| K4 | Signal window ends one day later: look-ahead into the skipped month | killed (2): IgnoresFutureAndSkippedPrices, MatchesTheFormula | killed (6) |
| K5 | Weights do not drift with prices | killed (1): NavDriftAndCostsMatchHandCalculation | killed (5) |
| K6 | Cost rate 10× too high | killed (1): NavDriftAndCostsMatchHandCalculation | killed (5) |
| K7 | Volatility with ddof = 0 | killed (1): MatchesTheFormula | killed (4) |
| K8 | The panel's last day is not a month end | killed (1): MonthEndIsTheLastDayOfEachMonth | killed (6) |
| K10 | A gap inside a window is ignored | killed (1): MissingPriceInWindowGivesNaN | killed (4) |
| K11 | Drawdown measured from the first NAV only | killed (1): KnownNav | killed (1) |
| K12 | Weight cap ignored | killed (1): RebalancesOnMonthEndsWithEqualCappedWeights | killed (3) |
| K13 | Turnover ignores names that were sold | killed (2): ExitedNamesStopContributing, NavDriftAndCostsMatchHandCalculation | killed (5) |

**Score: 12/12 killed by each suite.** Two findings came from the first pass:
- K1, K2 and K3 were caught only by the Python suite. The C++ tests had no value where numpy's two interpolation formulas round differently, and no tie at the cut-off. `LinearInterpolationLikePandas` gained such a value (taken from pandas) and `CutoffTiesFollowTheReference` was added; both kill their mutants.
- K9 ("the return into the first day of the slice is not zeroed") survived both suites. It is an equivalent mutant: the backtest starts on the first rebalance on or after that day, and nothing is held before it, so the rule could never change a result. The rule was removed from the code instead of tested.

**Run 4 — 2026-12-06, browser session layer (71 tests)**

Mutants target `cpp/wasm/book_session.hpp`; run against `BookSession.*` and
`SpeedTest.*`. Each mutant waits a second after the previous build, so `make`
sees the change (see the method note under Run 1).

| Mutant | Bug planted | Result | Failing tests |
|---|---|---|---|
| W1 | A fully filled maker stays in the shadow record | killed (3) | CrossingOrderFillsMakersAndRestsRemainder, MarketOrderSweepsLevelsAndNeverRests, ShadowMatchesEngineOverRandomFlow |
| W2 | Bid depth listed worst price first | killed (1) | DepthIsBestFirstAndCapped |
| W3 | The maximum price itself rejected | killed (1) | RejectsInvalidInputWithoutTouchingTheBook |
| W4 | A market order's unfilled remainder recorded as resting | killed (2) | MarketOrderSweepsLevelsAndNeverRests, ShadowMatchesEngineOverRandomFlow |
| W5 | A rejected order consumes an order id | killed (1) | RejectsInvalidInputWithoutTouchingTheBook |
| W6 | Depth returns one level more than asked | killed (1) | DepthIsBestFirstAndCapped |
| W7 | Simulated cancels bypass the shadow record | killed (1) | ShadowMatchesEngineOverRandomFlow |

**Score: 7/7 killed.** The first pass reported W4 as killed only by the
validation test, the same failure as W3. The pause between builds had been
left out, so W4 ran against W3's binary. With the pause, every mutant fails its
own tests. The run was repeated after the final change to the simulated flow,
with the same verdicts.

**Run 3 — 2026-12-05, optimized `OrderBook` (stage 3, 60 tests)**

Mutants target the new code: the intrusive FIFO, the tick window, the order-id
index and the buffered API (`cpp/src/order_book.cpp`,
`cpp/include/alphaloop/detail/flat_id_map.hpp`).

| Mutant | Bug planted | Result | Failing tests (`OrderBook` only) |
|---|---|---|---|
| M1 | New node not linked back to the old tail | killed (6) | Differential ×5, Matching ×1 |
| M2 | Unlink does not update the level tail | killed (6) | Differential ×5, API ×1 |
| M3 | New queue head keeps a stale `prev` link after a fill | killed (5) | Differential ×5 only |
| M4 | Best price never improves when a better level appears | killed (10) | Differential ×5, Matching ×3, API ×1, Window ×1 |
| M5 | Best price rescanned when a non-best level empties | killed (6) | Differential ×5, API ×1 |
| M6 | Levels copied to the wrong offset when the window grows downward | killed (2) | Window ×1, Differential (WidePriceRange) |
| M7 | No max-window check | killed (1) | Window ×1 |
| M8 | Cancel leaves the id in the index | killed (8) | Differential ×5, Matching ×2, API ×1 |
| M9 | Fully filled maker left in the index | killed (10) | Differential ×5, Matching ×4, API ×1 |
| M10 | Buffered submit does not clear the buffer | killed (2) | API ×2 |
| M11 | `volume_at` reads without a window bounds check | killed | Differential (WidePriceRange) in one run; segfault in the other |
| M12 | Backward-shift deletion uses `>` instead of `>=` | killed (6) | Differential ×5, FlatIdMap ×1 |
| M13 | No backward shift on erase | killed (6) | Differential ×5, FlatIdMap ×1 |
| M14 | Index grows only when completely full | killed | timeout: the probe loop never terminates on a full table |

**Score: 14/14 mutants killed** (run twice; same verdicts).

Notes:
- **The differential suite is the main safety net for the optimized code.** It caught 11 of 14 mutants, and it was the only suite to catch M3, a stale link that corrupts a queue only after a later cancel. No hand-written case reproduces that sequence.
- **M11 is undefined behaviour.** It is an out-of-bounds read. In the first run, the stray read returned a wrong volume and WidePriceRange failed. In the second, it segfaulted. The window unit test for out-of-window volume missed it both times. Bugs like this are why the suite also runs under ASan.
- **M6 and M11 only trigger once prices leave the initial ±2,048-tick window.** Before stage 3, no test grew the window: every differential band was ±20 ticks or less. Review of the new code found that gap, and it was closed with `OrderBookWindow.*` and WidePriceRange before this run.

**Run 2 — 2026-12-05, final stage-2 suite (25 tests)**

| Mutant | Bug planted | Unit tests | Differential |
|---|---|---|---|
| M1 | FIFO → LIFO within a price level | caught (2) | caught |
| M2 | Trade at the taker's limit instead of the maker's price | caught (4) | caught |
| M3 | Equal prices do not cross | caught (7) | caught |
| M4 | Cancel does not reduce the level's total volume | caught (1) | caught |
| M5 | Market order remainder rests on the book | caught (2) | caught |
| M6 | Fully filled maker left in the cancel index | caught (3) | caught |
| M7 | Emptied price level not erased after fills | caught (6) | caught |
| M8 | Partial fill not subtracted from the level total | caught (4) | caught |

**Score: 8/8 mutants killed by each suite independently.**

**Run 1 — 2026-12-05, before `CancelReducesLevelVolumeWhenOthersRemain` (24 tests, M1–M6)**

Unit tests missed **M4**: every cancel test removed the only order at its
price, so the level was deleted and its stale total never observed. The
differential test caught it. Fixed by adding
`Matching.CancelReducesLevelVolumeWhenOthersRemain`, which kills M4.

> Method note: a first attempt produced false "missed" results because the
> mutated source was rewritten within the same second as the previous build,
> so `make` did not recompile it. The procedure now deletes the object file
> and asserts the test binary was relinked before each run.
