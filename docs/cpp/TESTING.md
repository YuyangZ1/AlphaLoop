# C++ Engine — Testing & Verification

What is tested, how to run it, and the recorded results of every verification
run worth keeping. Newest results at the top of each table.

## Test suites

| Suite | File | What it checks |
|---|---|---|
| `OrderBook.*` | `cpp/tests/test_order_book.cpp` | Smoke tests on an empty book |
| `Matching.*` | `cpp/tests/test_matching.cpp` | One hand-written case per matching rule (the stage-1 spec, D-004) |
| `Differential.*` | `cpp/tests/test_differential.cpp` | Random operation streams run against `OrderBook` and a naive oracle (`cpp/tests/reference_book.hpp`); every step must agree (D-007) |

### Differential scenarios

Each scenario runs several fixed seeds; failures report `seed=… step=…` so any
failure can be replayed exactly.

| Scenario | Seeds | Limit / market / cancel | Price band | Purpose |
|---|---|---|---|---|
| BalancedFlow | 1–5 | 60 / 10 / 30 % | ±20 ticks | Frequent crossing, partial fills, cancels |
| CancelHeavyFlow | 11–13 | 45 / 5 / 50 % | ±20 ticks | Cancel-dominated flow, as in real books |
| MarketHeavyFlow | 21–23 | 55 / 30 / 15 % | ±20 ticks | Market orders sweeping several levels |
| DeepQueues | 31–33 | 65 / 10 / 25 % | ±3 ticks | Long FIFO queues; fills and cancels deep in a queue |

After **every** operation: trades (maker, taker, price, quantity), cancel
result, best bid, best ask and order count must match. Every 64 operations:
resting volume at every price in the band, on both sides.

## How to run

```bash
cd cpp
cmake -S . -B build && cmake --build build -j
ctest --test-dir build --output-on-failure

# Longer fuzzing (default is 20,000 operations per seed)
ALPHALOOP_FUZZ_OPS=1000000 ./build/engine_tests --gtest_filter='Differential.*'

# AddressSanitizer + UBSan
cmake -S . -B build-asan -DCMAKE_BUILD_TYPE=Debug -DALPHALOOP_SANITIZE=ON
cmake --build build-asan -j && ./build-asan/engine_tests
```

## Verification runs

| Date | Commit | Build | Ops / seed | Seeds | Result | Trades checked | Max book depth | Time |
|---|---|---|---:|---:|---|---:|---:|---:|
| 2026-12-05 | stage 2 (uncommitted) | Release `-O3` | 1,000,000 | 14 | 25/25 pass | 7,598,636 | 84 | 6.2 s |
| 2026-12-05 | stage 2 (uncommitted) | Release `-O3` | 200,000 | 14 | 25/25 pass | 1,518,496 | 76 | 1.2 s |
| 2026-12-05 | stage 2 (uncommitted) | Debug + ASan/UBSan | 200,000 | 14 | 25/25 pass, no sanitizer reports | — | — | — |
| 2026-12-05 | stage 2 (uncommitted) | Debug + ASan/UBSan | 20,000 | 14 | 25/25 pass, no sanitizer reports | — | — | — |
| 2026-12-05 | c1ff6b1 | Release + ASan/UBSan | — | — | 20/20 pass (unit tests only) | — | — | — |

## Mutation testing

A test suite is only useful if it fails when the code is wrong. Each mutant
below plants one realistic bug in `cpp/src/order_book.cpp`; the suite must
fail on every one. Numbers are failing test cases.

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
