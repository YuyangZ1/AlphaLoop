# C++ Engine — Testing & Verification

What is tested, how to run it, and the recorded results of every verification
run worth keeping. Newest results at the top of each table.

## Test suites

| Suite | File | What it checks |
|---|---|---|
| `OrderBook.*` | `cpp/tests/test_order_book.cpp` | Smoke tests on an empty book |
| `Matching/*` | `cpp/tests/test_matching.cpp` | One hand-written case per matching rule (the stage-1 spec, D-004); typed, runs on both books |
| `Differential/*` | `cpp/tests/test_differential.cpp` | Random operation streams run against each book and a naive oracle (`cpp/tests/reference_book.hpp`); every step must agree (D-007); typed, runs on both books |
| `OrderBookWindow.*` | `cpp/tests/test_order_book_window.cpp` | Tick-window growth in both directions, best price after growth, the max-window error, volume queries outside the window (D-009) |
| `FlatIdMap.*` | `cpp/tests/test_flat_id_map.cpp` | Order-id index edge cases, growth, and 500,000 random steps against `std::unordered_map` (D-010) |
| `OrderBookApi.*` | `cpp/tests/test_order_book_api.cpp` | Buffered submit clears its buffer; buffered and returning submit agree over 200,000 operations (D-011) |
| `BookSession.*` | `cpp/tests/test_book_session.cpp` | The browser demo's session layer (`cpp/wasm/book_session.hpp`, D-014): resting, crossing, partial fills, market sweeps, cancels, input validation, depth order and cap, and a shadow-vs-engine consistency check after every step of 3 × 20,000 random operations |
| `SpeedTest.*` | `cpp/tests/test_book_session.cpp` | The in-browser speed test runs both books on the benchmark flow and they produce the same trades |

Typed suites (D-008) run every case against `MapOrderBook` (stage-1 baseline)
and `OrderBook` (optimized). Total: **71 tests** — 2 smoke, 19 × 2 matching,
5 × 2 differential, 4 window, 4 flat map, 2 API, 10 session, 1 speed test.

### Differential scenarios

Each scenario runs several fixed seeds; failures report `seed=… step=…` so any
failure can be replayed exactly.

| Scenario | Seeds | Limit / market / cancel | Price band | Purpose |
|---|---|---|---|---|
| BalancedFlow | 1–5 | 60 / 10 / 30 % | ±20 ticks | Frequent crossing, partial fills, cancels |
| CancelHeavyFlow | 11–13 | 45 / 5 / 50 % | ±20 ticks | Cancel-dominated flow, as in real books |
| MarketHeavyFlow | 21–23 | 55 / 30 / 15 % | ±20 ticks | Market orders sweeping several levels |
| DeepQueues | 31–33 | 65 / 10 / 25 % | ±3 ticks | Long FIFO queues; fills and cancels deep in a queue |
| WidePriceRange | 41–43 | 60 / 10 / 30 % | ±5,000 ticks | Prices beyond the initial ±2,048-tick window, so the window grows in both directions (added in stage 3) |

After **every** operation: trades (maker, taker, price, quantity), cancel
result, best bid, best ask and order count must match. Every 64 operations:
resting volume on both sides — at every price in the band when the band is
±50 ticks or less, otherwise at 64 random prices in the band.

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
```

## Verification runs

| Date | Commit | Build | Ops / seed | Seeds | Result | Trades checked | Max book depth | Time |
|---|---|---|---:|---:|---|---:|---:|---:|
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

## Mutation testing

A test suite is only useful if it fails when the code is wrong. Each mutant
below plants one realistic bug; the suite must fail on every one. Numbers are
failing test cases.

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
