# C++ Engine — Design Decisions

Each entry records one decision: the context, what was chosen, the alternatives
considered, and the consequences. Entries are never deleted; a reversed decision
gets a new entry that supersedes the old one.

---

## D-001 · Prices as integer ticks
**Date:** 2026-12-05 · **Status:** accepted

**Context.** Order matching compares prices for equality and ordering, and uses
prices as keys for price levels.

**Decision.** Store prices as `std::int64_t` ticks (e.g. 1 tick = $0.01).
Conversion to and from decimal prices happens only at the system boundary.

**Alternatives.** `double` — rejected: rounding makes equality unreliable
(0.1 + 0.2 != 0.3), which can split one price level into two.

**Consequences.** Exact comparisons and hashing; tick size must be known per
instrument.

---

## D-002 · Correct reference implementation before optimization
**Date:** 2026-12-05 · **Status:** accepted

**Context.** Low-latency data structures (tick-indexed arrays, intrusive lists,
object pools) are easy to get subtly wrong.

**Decision.** Stage 1 builds the book on standard containers (`std::map` for
price levels, FIFO queue per level, hash map from order id for cancels).
The public interface is fixed now; later stages change only the internals.

**Alternatives.** Writing the optimized structure first — rejected: no trusted
baseline to test against or to measure speed-ups from.

**Consequences.** The stage-1 book becomes the oracle for randomized
differential tests and the baseline in benchmarks.

---

## D-003 · C++17, CMake, GoogleTest via FetchContent
**Date:** 2026-12-05 · **Status:** accepted

**Decision.** C++17 for portability across GCC and Clang; CMake as the build
system; GoogleTest pinned to v1.15.2 and fetched at configure time so no system
install is needed.

**Consequences.** The first configure needs network access to download
GoogleTest.

---

## D-004 · Matching semantics for stage 1
**Date:** 2026-12-05 · **Status:** accepted

**Decision.** The rules below are fixed by `cpp/tests/test_matching.cpp`:
- Price priority first, then time priority (FIFO) within a price level.
- Trades execute at the **resting (maker) order's price**.
- A limit order never trades through its own limit; any remainder rests at that limit.
- A market order fills against available liquidity and **never rests**; an unfilled remainder is discarded.
- `cancel` removes a resting order (including the remainder of a partially filled one) and returns `false` for unknown or fully filled ids.

**Deferred.** Duplicate order ids, zero quantity, self-trade prevention and IOC orders are not handled in stage 1 and will get their own entries.

**Consequences.** Tests act as the executable spec; the optimized book in stage 3 must pass the same suite unchanged.

---

## D-005 · Stage-1 book data structures
**Date:** 2026-12-05 · **Status:** accepted

**Decision.**
- Each side is a `std::map<Price, Level>`, sorted best-first: bids use `std::greater`, asks `std::less`, so `begin()` is always the best price on either side.
- Each `Level` holds a `std::list` of resting orders in arrival order plus a running `total` quantity.
- An `std::unordered_map<OrderId, Locator>` maps every resting order to its side, price and list iterator.
- Matching is one template function over the level type; the map's own comparator decides whether a limit price crosses, so the buy and sell paths share code.

**Why `std::list`.** Erasing one element leaves iterators to all other elements valid, so the iterators stored in the index stay correct through fills and cancels. A `std::vector` or `std::deque` would invalidate them.

**Complexity.** Best bid/ask O(1); cancel O(1) to find and unlink the order, plus O(log L) to drop an emptied level (L = number of price levels); new price level O(log L); each fill O(1).

**Known costs (targets for stage 3).** Every order and level is a separate heap allocation; map and list nodes are scattered in memory, which hurts cache locality and tail latency.

---

## D-006 · Zero-quantity orders are ignored
**Date:** 2026-12-05 · **Status:** accepted · **Supersedes:** the "zero quantity" item deferred in D-004

**Decision.** `submit` returns no trades and leaves the book unchanged when `quantity == 0`.

**Why.** Resting an empty order would create a level whose total is zero and break the invariant that every level on the book has positive volume.

---

## D-007 · Randomized differential testing against a naive oracle
**Date:** 2026-12-05 · **Status:** accepted

**Context.** Hand-written cases cover the rules one at a time but not their
interactions (a cancel in the middle of a queue that is later partially swept,
and so on). Stage 3 will rewrite the internals for speed and needs a safety net.

**Decision.**
- Oracle: `ReferenceBook`, a flat vector scanned on every operation. It shares no code or data structures with `OrderBook`, so the same bug is unlikely in both.
- Drive both with identical random streams from fixed seeds; compare all observable state after every step.
- 40% of cancels target a live resting order, the rest target any id (filled, cancelled, unknown). Measured: at 20% or below the balanced flow's book grows without bound (1,784 orders after 200k steps at 20%; 5,924 at 10%), which is unrealistic and makes the O(n) oracle quadratic. At 40% depth stays under ~85.
- Default 20,000 operations per seed keeps `ctest` fast; `ALPHALOOP_FUZZ_OPS` runs longer soaks.

**Alternatives.** Property checks only (invariants such as "best bid < best ask") — weaker: they cannot detect a wrong but internally consistent fill order.

**Consequences.** The optimized book in stage 3 must pass this suite unchanged. The suite's strength is measured by mutation testing; results are in TESTING.md.

---

## D-008 · Keep the stage-1 book as `MapOrderBook`; test both through one suite
**Date:** 2026-12-05 · **Status:** accepted

**Decision.** Before optimizing, the stage-1 implementation was copied unchanged
to `MapOrderBook` (`map_order_book.hpp/.cpp`). `OrderBook` is the optimized
book. `Matching.*` and `Differential.*` are typed GoogleTest suites
(`cpp/tests/book_types.hpp`) that run every case against both.

**Why.**
- The benchmark needs a fixed baseline in the same binary, so every optimization is measured against the same reference under the same conditions.
- Running one suite against both proves the optimized book has exactly the stage-1 behaviour; a separate copy of the tests could drift.

**Consequences.** Test count doubles for the shared suites. `MapOrderBook` is
not optimized further; it exists as a baseline and as a second implementation
for comparison.

---

## D-009 · Pooled nodes, intrusive FIFO, tick-indexed price levels (O1, O2)
**Date:** 2026-12-05 · **Status:** accepted; the growing tick array superseded by D-019 (pooled nodes and the intrusive FIFO stay) · **Supersedes:** the data structures of D-005 for `OrderBook`

**Context.** The baseline profile spent 61.2% of samples in `malloc`/`free`:
one `std::list` node per resting order and one `std::map` node per new price
level.

**Decision.**
- **O1.** Resting orders are `Node`s in one `std::vector`, reused through a free list. Each price level is a doubly linked FIFO of node indices (`uint32_t`), so resting, filling and cancelling an order never allocates once the pool has grown.
- **O2.** Each side stores its levels in a contiguous array indexed by `price - base`. The side tracks its best price and its number of non-empty levels. When the best level empties, the next best is found by scanning away from the touch; every other non-empty level is worse, so the scan is bounded by the gap to the next level.
- The window starts at ±2,048 ticks around the first price and grows geometrically when a price falls outside it.

**Why indices, not pointers.** Indices stay valid when the pool vector grows; pointers would not.

**Limitation (documented in `order_book.hpp`).** One side's resting prices must
fit within `kMaxWindowTicks` = 2^22 ticks; `submit` throws `std::length_error`
otherwise. Real exchanges enforce price bands far narrower than this. The scan
after a level empties is O(gap); in a book with sparse levels far apart it
would be slow, which is acceptable for the near-touch flow this engine targets.

**Alternatives.** A sorted vector of levels (O(L) inserts); a bitmap of
non-empty levels to make the scan O(gap / 64) — not needed at measured gaps.

**Result.** O1: 11.5 → 14.9 M ops/s; O2: → 18.2 M ops/s (BENCHMARKS.md).

---

## D-010 · Flat open-addressing map for the order-id index (O3)
**Date:** 2026-12-05 · **Status:** accepted

**Context.** After O2, `std::unordered_map` still allocated one node per
resting order and every cancel chased a pointer into a scattered node.

**Decision.** `detail::FlatIdMap` (`include/alphaloop/detail/flat_id_map.hpp`):
- One flat slot array, power-of-two capacity, load factor ≤ 1/2, splitmix64 hash so sequential ids spread evenly.
- Linear probing; erase uses **backward-shift deletion**, so there are no tombstones and probe lengths do not degrade under the cancel-heavy churn of a real book.
- Stores only the node index (`uint32_t`); side and price are read from the node.

**Verification.** `FlatIdMap.*` unit tests, including 500,000 random
insert/erase/find steps compared against `std::unordered_map`. Mutation
testing showed that breaking the backward shift is caught by both
`FlatIdMap.*` and the differential suite.

**Result.** 18.2 → 27.7 M ops/s; cancel p99 84 → 42 ns.

---

## D-011 · Buffered `submit(order, trades&)` overload (O4)
**Date:** 2026-12-05 · **Status:** accepted

**Context.** After O3, 41.5% of samples were `malloc`/`free`, almost all from
the `std::vector<Trade>` returned by every submit that trades.

**Decision.** Add `void submit(const Order&, std::vector<Trade>& trades)`, which
clears the buffer and appends trades. A caller that reuses one buffer never
allocates once it has grown. The returning `submit` is kept for convenience and
is a thin wrapper over the buffered one, so there is one matching path.

**Why not change the return type** (e.g. return a span into an internal
buffer): the returned view would be invalidated by the next call, which is an
easy misuse. An explicit caller-owned buffer makes ownership obvious.

**Verification.** `OrderBookApi.*`: the buffer is cleared before each call, and
the two overloads produce identical trades over 200,000 random operations.

**Result.** 27.7 → 47.5 M ops/s, p99.9 292 → 125 ns; allocation share 0.0%.

---

## D-012 · Benchmark methodology
**Date:** 2026-12-05 · **Status:** accepted

**Decision.**
- **Pre-generated flow.** Operations are generated before timing (`cpp/bench/order_flow.hpp`), so random-number generation and bookkeeping are not measured. Each run replays the same stream into a fresh book.
- **Steady state before timing.** 10,000 prefill orders and 200,000 untimed warm-up operations, then 2,000,000 timed operations.
- **Depth-proportional cancels.** A cancel hits a live order with probability depth / 10,000. A first version used a fixed rate and the book drained to 5 orders by the end of the run, which measured an almost empty book. The proportional rule holds depth at 1,629–2,960 orders.
- **Medians of 5 runs**; throughput from one clock read around the stream, latency from a read around every operation; a checksum over all trades guards against the compiler removing work and proves every implementation did identical work.

**Known limits of the measurement.**
- `steady_clock` on Apple M1 has 41.67 ns resolution, so latency percentiles are quantized and very fast operations report 0 ns.
- Run-to-run noise is up to 3%; smaller differences are not claimed.
- One machine, one compiler, single-threaded; no `-march=native` or LTO.

---

## D-013 · Continuous integration matrix
**Date:** 2026-12-05 · **Status:** accepted

**Decision.** One GitHub Actions workflow, run on pushes to `main` and on pull requests:
- C++ Release with **GCC and Clang**, warnings as errors, plus a benchmark smoke run that fails if the implementations' checksums differ.
- C++ Debug with **ASan + UBSan** (Clang), any report fatal, differential tests at 200,000 ops/seed.
- Python `pytest` against real **PostgreSQL 16 and Redis 7** service containers; unreachable services fail the run.

**Why two compilers.** GCC and Clang warn about different things, and code
that relies on one compiler's behaviour fails on the other. Locally only Apple
Clang is available.

**Why `-Werror` only in CI.** A warning added by a future compiler should not
stop someone building the project, but it should stop a merge.

**Why real services, not mocks, for the database and Redis.** Upserts,
column limits and Lua atomicity only exist in the real systems. The first run
against PostgreSQL found a column-width bug that mocked tests could not see
(details in `docs/TESTING.md`).

**Not included.** Benchmark numbers from CI runners: shared machines are too
noisy (BENCHMARKS.md records runs on fixed hardware instead). macOS runners:
same compiler family as the Linux Clang job, at a higher cost.

---

## D-014 · The engine in the browser: WebAssembly with a session layer
**Date:** 2026-12-06 · **Status:** accepted

**Decision.** The showcase site runs the order book itself, compiled to
WebAssembly with Emscripten (embind), from the same `cpp/src` files as the
native build. Three files in `cpp/wasm/`:
- `book_session.hpp`: a session around one `OrderBook`. It validates input, assigns order ids, and keeps a shadow record of resting orders so the page can draw a depth ladder and list the visitor's orders.
- `speed_test.hpp`: runs the benchmark's flow (`bench/order_flow.hpp`) through `MapOrderBook` and `OrderBook` in the browser, timed like `engine_bench`'s throughput run.
- `bindings.cpp`: converts between C++ structs and plain JavaScript objects. No logic.

**Why a shadow record instead of a depth API on `OrderBook`.** The engine's
interface is what matching needs, and its performance work (D-009 to D-011)
was measured against that interface. A ladder needs the set of non-empty
prices, which the tick-indexed levels can only answer by scanning. The session
learns those prices from the trades the engine reports, and asks the engine
for every quantity it shows (`volume_at`). `consistent()` checks the shadow
against the engine: same order count, same best prices, same volume at every
price. The tests run it after every step of 60,000 random operations.

**Why the session validates prices.** `OrderBook::submit` throws if resting
prices span more than `kMaxWindowTicks`. A visitor could type any price, and
Emscripten builds do not catch C++ exceptions by default, so a throw would
abort the module. The session rejects prices outside $0.01 to $10,000.00
before they reach the engine; that range is well inside the window.
Since D-019 the engine accepts any price, so the range now only keeps the
page's prices drawable; the check stays.

**Why tested natively.** The session is header-only C++ with no Emscripten
dependency, so `BookSession.*` runs in the same GCC, Clang and sanitizer CI
jobs as the engine. The JavaScript tests then cover only the boundary:
conversions, argument checks, and a checksum pinned to the native build.

**Build.** `scripts/build_wasm.sh`, using `em++` from PATH or the pinned
`emscripten/emsdk:4.0.10` Docker image. The CI job that builds and deploys the
site runs the same script. The output (`site/assets/wasm/`, 48 KB of JavaScript and 70 KB of
WebAssembly) is not committed, so the deployed module is always built from the
sources in the same commit.

**Not included.** Running the speed test in a Web Worker: the run takes well
under a second, and a worker would need a second copy of the module.
Self-trade prevention: deferred in D-004, so a visitor can trade against
their own resting order.

---

## D-015 · The backtest kernel: the research pipeline in C++, checked against Python
**Date:** 2026-12-06 · **Status:** accepted

**Decision.** The signal, the monthly portfolio and the daily NAV run in a C++
kernel (`cpp/include/alphaloop/backtest.hpp`, `cpp/src/backtest.cpp`), built as
a Python module with pybind11 (`cpp/python/kernel_module.cpp` →
`backtest/_kernel*.so`). `backtest/kernel.py` converts between DataFrames and
arrays and returns the same DataFrames as the Python functions. The Python
modules (`strategy/signal.py`, `strategy/portfolio.py`, `backtest/engine.py`)
stay the reference and the code the published results come from.

**Why the whole pipeline, not only the NAV loop.** Profiling one parameter
set in Python: signals 45%, portfolio 25%, NAV loop 30%. A parameter sweep
changes the signal's parameters, so a kernel that only replaced the loop would
leave most of the time in pandas.

**Why picks must match exactly.** Picks are discrete: a name just above the
selection cut-off is held, one just below is not. A difference in the last bit
of a cut-off could flip a pick and change every NAV after it. So:
- **Quantiles reproduce numpy operation by operation.** pandas passes `q × 100` to `np.percentile`, which divides by 100 again, then interpolates from the nearer end (`b − (b − a)(1 − γ)` when γ ≥ 0.5). The kernel does the same. A test compares it with pandas for equality, not closeness.
- **No fused multiply-add.** Clang on arm64 contracts `b − d × (1 − γ)` into one FMA instruction, which rounds once instead of twice. The first comparison found a one-bit difference this way. `cpp/src/backtest.cpp` is compiled with `-ffp-contract=off`.
- **Everything else to 1e-12, picks exactly.** Rolling windows cannot be bit-identical: pandas updates rolling sums incrementally, the kernel subtracts running sums. Signals differ in the 14th to 15th digit. The tests compare dates, tickers and weights exactly and floating-point results to a relative 1e-12. On the real in-sample panel, all 96 parameter sets give identical picks and NAV within 6.4e-16.

**Why signals only on rebalance days, from running sums.** The reference
computes rolling windows for all 375 days and then reads one row a month. The
kernel computes a signal only on month-ends, and builds per-asset running
sums of log returns, returns and squared returns once per panel, so any window
is a subtraction. Variance comes from the sums
(`(Σr² − (Σr)²/n) / (n − 1)`). Cancellation is small for daily returns: the
mean is about 1/20 of the standard deviation or less, so Σr² is barely larger than the
centred sum. A running count of missing returns marks incomplete windows. The
effect of each step is in BENCHMARKS.md.

**Missing prices: no carry-forward, now explicit.** pandas 2's `pct_change()`
carries the last price forward over a gap by default; pandas 3 does not. CI
installs pandas 3, so the reference could have changed meaning with a version
bump. The reference now passes `fill_method=None` everywhere, and the kernel
follows the same rule: a missing price gives a missing return on that day and
the next, and a window containing one has no signal. A delisted name therefore
drops out of the ranking instead of looking like a zero-volatility stock. The
published panels have no interior or trailing gaps, so nothing changed: the
in-sample and out-of-sample results are reproduced exactly, and the
survivorship-bias-free panel (27,291 trailing gaps from delistings) gives the
same 1,209 positions and the same metrics under either rule.

**Why the sweep is in-sample only.** `scripts/sweep_backtest.py` loads the
in-sample panel only. The out-of-sample window was run once with frozen
parameters; a grid searched on it would be a fit to the test set.

**Build and CI.** `scripts/build_kernel.sh` configures CMake with
`ALPHALOOP_BUILD_PYTHON=ON` against pip's pybind11 and writes the module next
to `backtest/kernel.py` (gitignored). The C++ code is tested by GoogleTest in
the GCC, Clang and sanitizer jobs; the Python job builds the module and runs
`tests/test_kernel.py` with `ALPHALOOP_REQUIRE_KERNEL=1`, so a missing build
fails instead of skipping.

**Not included.** Threads for the sweep: 96 sets take 39 ms. Sharing signals
between sets with the same lookback: possible, but the per-set time is
already below the cost of building the panel. A dead rule from the first
version, "the return into the first day of the slice counts as zero", was
removed: mutation testing showed it could never change a result, because
nothing is held before the first rebalance (TESTING.md, run 5).

## D-016 · Separating the speed-up: variants of the kernel, and day-major running sums
**Date:** 2026-12-15 · **Status:** accepted

**Decision.** The kernel can run in four variants beside production: two-pass
or running-sum windows, on every day or on month-ends only
(`Variant`, `compute_signals`, `select_positions` and `sweep_timed` in
`backtest.hpp`; `run_variant` and `sweep_timed` in the Python module).
Production keeps running sums on month-ends; `build_positions` is now
`select_positions(compute_signals(..., Variant{}))`. A vectorised numpy
version of the pipeline (`backtest/vectorized.py`) has the same variants, and
a pandas variant changes only the reference's windows, to running sums.
`scripts/bench_ablation.py` times all of them against the pandas reference.

**Why.** The first comparison (D-015, 260×) set the reference against the
finished kernel, which differs in language, window method and signal days at
once. A single number cannot say how much each contributes, and "C++ is 260×
faster than Python" would be the wrong reading of it. Varying one factor at a
time shows the split (BENCHMARKS.md, the ablation): 270× = 1.51× (running
sums inside pandas) × 14.6× (pandas → numpy) × 3.83× (month-ends only) ×
3.18× (numpy → C++); against two-pass windows, running sums are 8.8–32×.

**Why a numpy version.** Without it the language step would compare C++ with
pandas, which also differs in its per-date Python loops. Vectorised numpy is
the fair comparison for C++: the same algorithm, no Python loop per date.

**Why a pandas variant with running sums.** The first version of the chain
went from the reference straight to numpy with running sums, which changes
the language and the window method in one step. The pandas variant keeps the
reference's code except the windows, so the chain changes one factor per
step. It showed that the window method matters little inside pandas (1.5×),
since pandas' rolling windows are already incremental.

**Why the variants must agree before they are timed.** A variant that is fast
because it skips work, or reads the wrong day, would make the table wrong.
`bench_ablation grid` checks every variant against the reference on all 96
sets (picks exactly, NAV to 1e-12) and stops on a difference. Tests do the
same on random panels with gaps (`tests/test_vectorized.py`,
`BacktestVariants.*`), and compare numpy signals with the reference's on
every day, not only month-ends.

**Why day-major running sums.** The running sums were stored stock by stock
((days + 1) values per stock). A rebalance day reads one day across all
stocks, so each read was a different cache line; on a 2,520 × 500 panel the
C++ running-sum signals were slower than numpy's. They are now stored day by
day ((days + 1) × stocks, one day's stocks contiguous): 2.8–4.1× faster on
that panel, unchanged on the in-sample panel (0.21 ms per set), and
bit-identical results, since each sum adds the same values in the same order.
Returns stay stock by stock, which is what the two-pass windows read.

**Precision, measured.** D-015 argued the running-sum variance loses little
because the mean is small against the spread. Measured against exact
rational arithmetic, its relative error is 1e-15 to 1e-14 in that regime,
and on the real panel the largest mean/sd over any window is 0.15, where
signals agree with two-pass ones to 3.2e-15. The error reaches 1e-7 at mean/sd
of 1,000 over long panels; that would need a shifted sum or Welford's update,
not needed for daily returns (BENCHMARKS.md, precision).

**Not included.** A pandas variant with two-pass windows: pandas never
computed windows that way, so it would measure code nobody wrote. Threads:
every timing is single-threaded so the language comparison is like for like.


---

## D-017 · Real exchange data: one NASDAQ TotalView-ITCH day, kept local
**Date:** 2026-12-16 · **Status:** accepted

**Context.** The engine has only been tested and timed on generated order
flow. Real flow has what generated flow lacks: bursts at the open and close,
most orders cancelled soon after they are placed, quotes far from the touch,
and thousands of books at once. The roadmap item replays one real trading
day through the engine.

**Decision.** Use NASDAQ's public TotalView-ITCH 5.0 sample for
**30 January 2019** (`01302019.NASDAQ_ITCH50.gz`, 4,764,426,091 bytes
compressed), downloaded from NASDAQ's sample directory
(emi.nasdaq.com/ITCH/Nasdaq ITCH/). It is stored in `data/itch/`, which is
gitignored, and read compressed as a stream, so the uncompressed day never
touches the disk.

**Why this day.**
- Size. The 2019 files are 3.5–5.6 GB compressed; the 2025–2026 files are
  8–17 GB, too large for a laptop with little free disk and 8 GB of memory.
- It is an ordinary Wednesday with full volume, and the afternoon of an FOMC
  rate decision, so the feed is dense. The smallest file (30 December 2019)
  is a thin holiday-week session.
- The format is unchanged: ITCH 5.0 is still the current version, so the
  parser works on newer days as they are.
- This day is widely used, so message counts published by others give an
  outside check on the parser.

**Why one day.** The goal is to test the engine's correctness and speed on
real flow, not to research a strategy. One day holds hundreds of millions of
messages across about 8,000 instruments, including the opening and closing
crosses and trading halts. A second, recent day can be added later to show
the results carry over.

**Integrity.** The checksum file listed beside the data is not served (the
server returns 404 for it), so the download is checked by its size against
the directory listing and by gzip's own CRC-32 and length check over the
whole file (`gzip -t`). The parser adds a third check: the stream must split
exactly into length-prefixed messages and end with the end-of-messages
system event.

**What is published.** No terms are posted beside the sample files, so they
are treated as NASDAQ's copyrighted data: the files, and any order-level or
tick-level output derived from them, are never committed or put on the site.
Only aggregate results are published (message counts by type, consistency
check results, throughput and latency), as with the WRDS data.

**Alternatives.** A paid historical feed or a vendor's normalised book data:
not available, and a vendor's normalised data would skip the parsing and book
building this item is meant to test. Generated flow shaped like real flow:
cannot show behaviour nobody thought to generate.

---

## D-018 · The ITCH reader: strict, header-only decoding over a gzip stream
**Date:** 2026-12-16 · **Status:** accepted

**Decision.** `cpp/include/alphaloop/itch.hpp` decodes ITCH 5.0 messages and
cuts a byte stream into them; `cpp/src/itch_file.cpp` reads a sample file,
decompressing gzip with zlib as it reads. `cpp/tools/itch_stats.cpp` reads a
whole day and reports counts and structure checks.

- **Decoding into plain structs, dispatched to a handler at compile time.**
  `decode()` reads the fields of the message type and calls the handler's
  `on(const T&)`. The handler is a template parameter, so the call is
  resolved at compile time and can be inlined: the book rebuild in step 4 will
  be a handler, with no virtual call or `std::function` per message.
- **Strict.** Every known type has a fixed length, checked on every message;
  an unknown type or a wrong length throws `ParseError` naming the message
  number and byte offset. A reader that skipped what it did not understand
  would go on decoding garbage after the first misread byte, and every book
  after it would be wrong without a sign.
- **Chunking cannot change the result.** `StreamParser::feed` takes chunks of
  any size. Whole frames are decoded in place without copying; a frame cut
  by a chunk boundary, even inside its 2-byte length, is carried over and
  completed by the next chunk. `finish()` fails if the stream ends inside a
  frame. Tests feed the same stream whole, a byte at a time and in random
  chunkings and require the same messages.
- **Only the fields a book needs, plus those that describe the day.** The
  seven order messages, and the system events, stock directory, trading
  actions, trades, crosses and broken trades. The other ten types (NOII,
  Reg SHO, market participant position and so on) are length-checked and
  passed on as headers.
- **Streaming decompression.** The day is 4.8 GB compressed and 11.2 GB
  uncompressed; zlib inflates it in 1 MB chunks, checking each gzip
  member's CRC-32 and length, and reads concatenated members as gzip does.
  A truncated or corrupt file is an error.

**Checks on the real day.** `itch_stats` requires the day to open with the
start-of-messages event and close with the end-of-messages event as its last
message, the parser to consume exactly the decompressed bytes, timestamps
never to decrease, and every stock message to name a locate code from the
day's directory. A directory entry may be re-sent for the same symbol (it
was once, at 05:16, when an attribute changed); a locate code reassigned to
a different symbol would be an error.

**Outside checks.** The total, 368,366,634 messages in 11,245,883,092 bytes,
equals what three independent parsers report for this file, and AAPL's
1,656,597 book messages equals what one of them reports. gzip records the
uncompressed size modulo 2^32 (2,655,948,500); 11,245,883,092 is that plus
2 × 2^32.

**Alternatives.** Memory-mapping the uncompressed file: faster to read, but it
needs 11.2 GB of free disk and the laptop has little to spare; step 6 times
the book separately from decompression, so the reader's speed does not limit
the book's measurement. A parsing library: none is small and current, and
the format is short enough to implement from its tables and test fully.

---

## D-019 · Books for real data: a window near the touch, far prices kept apart
**Date:** 2026-12-16 · **Status:** accepted (implemented in step 3); the default window of 4,096 levels superseded by D-022 (1,024)

**Context.** The engine keeps each side's price levels in one tick-indexed
array that grows to cover every price that has rested on it and never shrinks
(D-009), up to `kMaxWindowTicks` (4,194,304) levels. Step 2 measured the
books of 30 January 2019 against that design with `cpp/tools/itch_survey.cpp`,
which tracks every live order and replays the engine's growth rule.

**What the survey found.**
- The feed is consistent: 0 modifications of unknown orders, 0 reused order
  references, 0 executions or cancels larger than the order, and every order
  gone by the end of the day. Peak: 1,742,866 live orders at 15:57:46; the
  largest book, AAPL, held 42,774.
- **Stub quotes.** 6,185 of the day's 17,389 book sides would exceed the
  window: a market maker's quote at $199,999.99 (the largest price the format
  allows) or at a fraction of a cent rests on the same side as orders near the
  market, often all day. The widest span of prices resting at the same time is
  $199,999.99, so a window that could shrink would not help either. The
  arrays all books would need come to about 325 TiB.
- **Almost all activity is near the touch.** Measured in levels (cent ticks
  at or above $1, 1/10,000 below), 99.43% of new orders are within 1,024
  levels of their side's best price and 99.99% within 65,536; 15,716 of
  191.8 million (0.008%) are more than a million away.
- **The next-best scan is a trap.** When the best level empties, the engine
  walks the array level by level to the next non-empty one. 4,276 times in
  the day that next level was more than a million levels away.
- **Ticks.** No price at or above $1 has a fraction of a cent (Reg NMS);
  718,627 add orders below $1 do. Only 5,495 of 8,695 books are whole cents
  throughout, because stub bids below a cent sit in the others.

**Decision.** Change the book's level storage, keeping its interface,
priority rules and the `MapOrderBook` baseline:
1. **Level index instead of raw ticks.** A price maps to
   `p < $1 ? p : 10,000 + (p − $1) / $0.01` in 1/10,000 units: exact for every
   price the feed carries, monotonic, and 100× fewer levels above $1.
2. **A dense window near the touch, a sorted map beyond it.** Levels within a
   bounded window around the best price live in the array; levels outside it
   live in an ordered map. The window may move with the market; levels that
   fall outside move to the map and back.
3. **A bitmap of non-empty levels in the window,** so the next best price is
   found a 64-level word at a time; past the window, it is the map's first
   entry.

New orders and the best price stay in the array in all but a few hundredths
of a percent of cases, so the fast path is unchanged for real flow; stub
quotes cost a map insert, once.

**Alternatives.**
- Replay with `MapOrderBook` (a sorted map per side): correct, and kept as the
  reference the rebuilt books are compared against, but it gives up the
  array's speed on every message, not just on stub quotes.
- Raise `kMaxWindowTicks`: the widest span needs 20 million levels even with
  the level index (320 MB per side), across 17,389 sides.
- Drop orders far from the market: the books would no longer equal NASDAQ's.

**Implementation (step 3).**
- `OrderBook(window_levels = 4096)`: the window is a power of two, at least
  64 levels; each side allocates it on its first order. A bitmap word per 64
  levels; the next worse level is found with count-leading/trailing-zeros.
- Invariant: when a side has orders, its best level is in the window, and
  every map level is worse than every window level. A new best outside the
  window, or an emptied best whose successor is in the map, moves the window
  so that the new best sits at its centre: the window's non-empty levels are
  read off the bitmap, those it no longer covers go to the map, and map levels
  it now covers come back. A touch creeping one tick at a time moves it once
  per half window at most.
- Prices are the book's own integers; the level index of point 1 is
  `itch::level_index`, applied by the replay (step 4), with its inverse
  `itch::level_price`. A price at or above $1 that is not a whole number of
  cents is an error.
- Feed operations, on both books and on the reference model: `add` (rest
  without matching; refuses a used id or zero quantity), `reduce` (keeps time
  priority; at zero removes the order), `cancel`, and `replace` (a new id,
  price and quantity on the same side, at the back of the queue), plus
  `depth(side, levels)`. The window limit `kMaxWindowTicks` and its error are
  gone: any 64-bit price can rest.
- Verified: 153 tests including 12 × 2 feed-operation and 9 window cases and
  two new differential scenarios with stub quotes and a drifting market;
  sanitizers; mutation run 8 (23/23 after one added test). On generated flow,
  where every order is near the touch, throughput equals `main`'s
  ([BENCHMARKS.md](BENCHMARKS.md)).

## D-020 · Replaying the day: one book per instrument, the feed as the authority
**Date:** 2026-12-17 · **Status:** accepted (step 4)

**Context.** Step 3 gave the books the operations a feed needs. Step 4 replays
the whole of 30 January 2019 through them: 363 million book messages over
8,695 instruments.

**Decision.**
1. **The feed is applied, not re-matched.** An add rests as it is, even when
   it crosses (opening and closing crosses lock and cross the book); an
   execution (E or C) or a partial cancel (X) takes shares off the order in
   place; a delete removes it; a replace moves it to a new reference, price
   and size on the same side, at the back of the queue. Matching incoming
   orders again would reproduce NASDAQ's matching only for displayed liquidity:
   hidden orders, crosses and routing are not in the book messages, and the
   feed already reports the outcome of each.
2. **One book per instrument,** found by the message's stock locate code (a
   table of 65,536 slots), created at its first order. Order references are
   unique for the day across instruments, but each message names its locate,
   so a reference is looked up only in its own book; an execution naming
   another instrument's order does not land.
3. **Messages that do not land are counted, not thrown.** An execution,
   cancel, delete or replace must name a live order, may not take more shares
   than it has, and a new reference must be unused. A consistent feed and a
   correct replay count zero of each; a throw would stop at the first and hide
   how many there are.
4. **Checks from the feed itself.** The replay keeps a running count of live
   orders; at the start of every hour and at the end it must equal the orders
   on all books, counted book by book. Every book must be empty at the end of
   the day. The peak of live orders and each book's peak are compared with the
   step 2 survey, which tracked orders with its own code.
5. **`Replay<Book>` is a template** (`cpp/include/alphaloop/itch_replay.hpp`),
   so the same replay runs on `OrderBook` and `MapOrderBook`, and the tests run
   on both. The tool is `cpp/tools/itch_replay.cpp`; its window size is an
   option, measured below.

**Results (step 4).** Every one of 363,118,215 book messages landed; 21 hourly
checks agree; 0 orders left; peak 1,742,866 live orders at 15:57:46 and AAPL's
peak of 42,774, both as in the survey. `OrderBook` and `MapOrderBook` give the
same counts. At 16:00 the AAPL book's touch was $165.24 / $165.27, around the
day's published close of $165.25.

| Book | Window | Window moves | Time for the day | Peak memory |
|---|---:|---:|---:|---:|
| `OrderBook` | 4,096 | 69,714 | 54.6 s · 60.6 s | 938–954 MB |
| `OrderBook` | 1,024 | 718,131 | 54.9 s · 56.6 s | 613–626 MB |
| `MapOrderBook` | — | — | 170.3 s | 261 MB |

Times include reading and decompressing the 4.8 GB file (18.6 s alone, D-018);
one machine, back-to-back runs. The first run of the day took 269 s, with
the file read cold from disk; every later run took 55–61 s. Step 6 measures
the books alone and on a quieter machine.

**What the numbers say.** Both windows replay at the same speed; the larger
one moves ten times less but holds 4,096 levels × 16 bytes per side, which
for 17,389 sides is most of its memory. The window stays at 4,096 for now;
step 6 measures the trade-off without the reader's cost.

**Alternatives.**
- Re-match the orders with `submit`: rejected for point 1.
- One book keyed by reference for all instruments: the locate code is in
  every message, so it would only add a lookup.
- Stop at the first inconsistency: rejected for point 3.

**Update (step 6).** The default window is now 1,024 levels: D-022.

## D-021 · Auditing the rebuilt books against the exchange's own executions
**Date:** 2026-12-17 · **Status:** accepted (step 5)

**Context.** Step 4 showed that every message of the day lands on the rebuilt
books. That proves the books hold the right orders; it does not prove they
hold them in the right order. The feed names the resting order each execution
hit, so the exchange's matching can be compared with the books' queues.

**Decision.** `cpp/include/alphaloop/itch_audit.hpp` (`Audit<Book>`) and the
tool `cpp/tools/itch_audit.cpp`:
1. **Where each executed order stood.** Before an execution is applied, the
   rebuilt book says where the order is: first in the queue at its side's best
   price, behind other orders at the best, or below the best. Under price-time
   priority a plain execution (E) is always the first. Executions at a price
   (C) are counted apart: most are crosses, which do not fill in queue order.
   Sessions come from the system events (before, during and after market
   hours) and the trading actions (halted or paused instruments).
2. **The touch after every message.** A best bid above the best ask is a
   crossed book, equal to it a locked one; both are counted and timed.
3. **Both books, the whole day.** `MapOrderBook` replays alongside, and every
   book's full depth on both sides is compared at the start of every hour and
   at the end.
4. **Orders passed over.** When an execution finds orders ahead of it, the
   order first in that queue is followed to its next event (executed, part
   cancelled, deleted, replaced) and how soon it comes.

Two operations were added to both books for this: `order_info(id)` (side,
price, shares, orders ahead) and `front(side)` (the next order to trade);
and `rename(old, new)`, used by the experiment below.

**Results on 30 January 2019.**

| Plain executions (E) | Executions | First at the best | Behind at the best | Below the best |
|---|---:|---:|---:|---:|
| Before market hours | 43,728 | 100% | 0 | 0 |
| Market hours | 7,998,757 | 99.912% | 7,032 | 0 |
| After hours | 54,510 | 99.956% | 24 | 0 |

- No plain execution of the day hit an order below its side's best price.
- The 7,056 executions behind others (all sessions) trace to 1,140 orders
  passed over; 1,089
  of them were executed next, 708 in the same nanosecond, that is in the same
  match, with their execution reported after those behind them. 50 were
  deleted, 1 part cancelled. Only 2 of the 1,140 carried a market participant
  id. 83% of the 7,056 share their nanosecond with another such execution.
- Executions at a price (C) in market hours: 157,741, of which 17% first at
  the best, as expected of crosses.
- Crossed or locked books: none before, during or after market hours; 7
  crossed and 6 locked episodes while an instrument was halted or paused.
- `OrderBook` and `MapOrderBook`: 21 checkpoints, 120,364 book comparisons,
  no difference.

**Which replace rule NASDAQ uses.** The specification does not say whether a
replace keeps the order's place. The engine sends it to the back. The
alternative, keeping the place when the price is unchanged and the size not
larger (`--replace-keeps-place`; 415,545 of the day's replaces qualify),
raised the executions behind others in market hours from 7,032 to 7,577. The
data favours the rule the engine uses.

**Not explained.** For 152 passed-over orders the next event came more than
a second later, and 50 were deleted rather than executed; the public feed does not show why (order
conditions it does not carry are a possibility). About 200 orders, against
8 million plain executions in market hours.

**Alternatives.**
- Compare only aggregates (volumes at the touch): would not test queue order.
- Re-run the matching from the orders: hidden orders and crosses are not in
  the book messages (D-020).

## D-022 · The window size, chosen on the real day: 1,024 levels
**Date:** 2026-12-18 · **Status:** accepted (step 6) · **Supersedes:** the default window of D-019 (4,096)

**Context.** D-019 gave `OrderBook` a window of price levels around the best
price, 4,096 levels by default, chosen before the books had run on a real
day. Step 4 found that a 1,024-level window replayed the day as fast with
less memory, but its timings included reading and decompressing the file.
Step 6 measures the books alone (`cpp/bench/itch_bench.cpp`,
[BENCHMARKS.md](BENCHMARKS.md#on-the-real-day-nasdaq-itch)).

**What the measurements show.**
- **Speed is flat from 1,024 to 4,096.** Two sessions, three alternating rounds each: 1,024, 2,048 and 4,096 levels within 2% of one another, less than one window's spread between its own runs. 256 levels is 12% slower (it moves too often), 16,384 is 7% slower.
- **Memory grows with the window,** because each of the day's 17,389 book sides allocates its window at its first order: 720–826 MB peak at 1,024, 968–988 MB at 2,048, 1,128–1,218 MB at 4,096 (sessions differ by about 100 MB).
- **The slowest messages follow the allocation.** At 4,096 the slowest 0.01% of adds, deletes and replaces were slower than `MapOrderBook`'s (add p99.99: 8,000 vs 4,292 ns). At 1,024, which moves its window ten times as often but allocates a quarter as much, add p99.99 is 3,125 ns and p99.9 750 ns (4,096: 1,333). `OrderBook` is then faster than `MapOrderBook` for every message type up to p99.9, and at p99.99 for all but executions (4,958 vs 4,166 ns).

**Decision.** `OrderBook::kDefaultWindowLevels` = 1,024. The window remains a
constructor argument (`--window` in the ITCH tools), a power of two of at
least 64 levels.

**Alternatives.**
- Keep 4,096: same throughput, 300–400 MB more memory on the day and a longer tail.
- 2,048: no faster than either neighbour, more memory than 1,024.
- 256 or smaller: least memory, but the window moves too often (12% slower).
- Allocate windows lazily by page, or from a pool, to shorten the first order of a side: a further option if the tail matters more; not needed at 1,024.

**Verification of the change.**
- Release and ASan + UBSan 200/200; the tests name the constant, not its value.
- The step 5 audit at the new default, with `MapOrderBook` alongside: every count identical to the 4,096 run (231 s).
- Generated flow (`engine_bench`), the 4,096 build against the 1,024 build, three alternating rounds: within the 3% noise floor for every implementation, same trade checksum.
- `itch_bench` under ASan + UBSan on the full day with `--latency`: consistent, no report (538 s).

## D-023 · More NASDAQ days: every public day that fits on the disk
**Date:** 2026-12-20 · **Status:** decided before any new day was processed

**Context.** Steps 0–6 rebuilt, audited and timed one day, 30 January 2019
(D-017). One day leaves open whether its results are a property of the
engine or of that day. The tools are built; each further day is a matter of
running them.

**Which days.** Every TotalView-ITCH 5.0 full-day file in NASDAQ's public
directory (emi.nasdaq.com/ITCH/Nasdaq ITCH/) whose compressed size is at
most 13.1 GB, so that one file and the working space fit on this machine's
free disk. On 2026-12-20 the directory holds 22 day files; the 2018 samples
are gone (only their checksum files remain). 20 files qualify: 30 January
2019 (done) and 19 more, from 2019, 2020, 2021, 2025 and 2026. Two 2026
files (16.2 and 17.9 GB) do not fit. The set is fixed by this rule, not
chosen by result.

**Method, the same for every day.**
- Download to a temporary directory outside the repository; the file is
  deleted once the day is processed, and only the aggregate JSON of each tool
  is kept, under `data/itch/derived/days/` (gitignored, D-017).
- Integrity: NASDAQ's checksum files are not served (404), so a file must
  have the size the server reports, decompress to its end, and pass
  `itch_stats`'s structural checks (lengths, timestamps, start and end
  events, locate codes).
- `itch_replay` with `OrderBook` at the default window: every message lands,
  the live-order count matches the books every hour, every book is empty at
  the close.
- `itch_audit` with `MapOrderBook` alongside: queue position of every
  execution by session, crossed and locked touches, and full-depth equality
  of the two books at every hourly checkpoint. If the two books do not fit in
  memory for a large day, that day runs with `--no-shadow` and says so.
- `itch_bench`: `OrderBook` at the default window and `MapOrderBook`, three
  runs each, alternating, median reported, as in step 6.

`scripts/itch_days.py` runs this for each day and resumes where it stopped.

**Results (2026-12-22).** All 20 days processed; numbers by day in
[BENCHMARKS.md](BENCHMARKS.md#across-twenty-nasdaq-days).
- Every day passed `itch_stats`; every replay was consistent (no message that
  did not land, 0 hourly mismatches, every book empty at the close); every
  audit ran with the shadow book: 3,300,266 book comparisons over the 20
  days, **0 differences**. No day needed `--no-shadow`.
- Plain executions first in the queue at the best price, market hours:
  99.604% to 99.931% by day, 223,123,980 executions in all.
- `OrderBook` against `MapOrderBook`: 3.81× to 5.00× by day.
- 30 January 2019 reproduced the step 5 audit exactly (363,118,215 book
  messages, peak 1,742,866, 99.912%, 0 differences).

**Plain executions below the best: 545 over the 20 days, all at halt
reopenings.** 30 January 2019 had none; most other days have a few (0 to
155). The 12 on 15 May 2026 were traced message by message: all are one
stock, at 10:36:49.913 and 10:42:48.556. The stock was paused repeatedly
that morning (trading action P, limit up-limit down). Each pause ended with a
halt cross: the cross print (Q, at $4.73 and $4.10), the trading action back
to T in the same nanosecond, then the individual fills of the cross over the
next millisecond: C messages at the cross price for orders priced through it,
E messages for orders resting at it. The audit assigns a session from the
trading state when each execution arrives, so these fills count as market
hours. While they are reported, bids priced through the cross are still on
the book and not yet reported filled, so an E at the cross price looks below
the best. Both books agree on every message; the exchange's matching and the
rebuilt books are consistent. The audit's session rule, not the books, is
what misclassifies them. The six crossed touches in market hours, all on
13 July 2021, are probably the same effect; not traced.

**Run notes.**
- One run stopped twice for reasons outside the method: a failed day's
  download was not deleted, the disk filled, and a process could not be
  stopped without a restart; later the NASDAQ server timed out on a download.
  `scripts/itch_days.py` now deletes a failed day's file and retries the
  server. The affected days (2025-12-17, 2025-12-18, 2026-05-15) were rerun
  from the start.

## D-024 · A second platform: Linux x86-64 on a GitHub-hosted runner
**Date:** 2026-12-22 · **Status:** method decided before the first run

**Context.** Every figure in [BENCHMARKS.md](BENCHMARKS.md) comes from one
machine, an Apple M1 (arm64, Apple Clang). Exchange systems run on Linux
x86-64 servers with GCC or Clang. One machine leaves open whether the
speed-up of `OrderBook` over `MapOrderBook` is a property of the code or of
the M1's caches and memory system.

**Options.**
- Docker on the M1: runs arm64 Linux, or x86-64 under emulation; neither
  measures x86-64 hardware. Rejected.
- A rented cloud server: real hardware, but costs money and needs an account
  and keys outside the repository.
- A GitHub-hosted runner (`ubuntu-24.04`, x86-64): free for a public
  repository, defined in the repository, repeatable by anyone. It is a shared
  virtual machine, so absolute times move between runs. Chosen.

**Method.** `.github/workflows/bench-linux.yml`, started by hand only
(`workflow_dispatch`); it never runs on a push.
- Records the machine (`lscpu`, memory, kernel, compiler) with the results.
- Release build with GCC, default flags as on the M1 (`-O3 -DNDEBUG`, no
  `-march`); the C++ tests run first.
- Generated flow: `engine_bench --impl all --runs 5`, three rounds.
- A real day: 30 January 2019, the day of steps 2–6, downloaded from NASDAQ's
  public directory onto the runner, never into the repository. Its size must
  equal the server's; every run must apply its 363,118,215 book messages and
  pass the replay's checks. `itch_bench` with `OrderBook` and `MapOrderBook`,
  three rounds alternating, medians; then one `--latency` run of each.
- `scripts/linux_bench.py` checks every run (consistent, same message count
  in every run, the day's known count, one trade checksum across
  implementations) and writes the summary; the job fails otherwise. The raw
  JSON and text are kept as a workflow artifact.

**What is compared.** The ratio of the two books, measured alternately on
the same runner, against the M1's ratio for the same day and the same
generated flow. Absolute throughput is reported with the CPU model and is
not compared across machines.

**Configurations (2026-12-23).** The runner differs from the M1 in more
than the instruction set, so the workflow can now run several
configurations in one job, to tell the differences apart:
- Compiler: `gcc` (GCC 13) and `clang` (the runner's Clang), each its own
  Release build, each passing the C++ tests first.
- Page size: macOS on the M1 maps memory in 16 KB pages; Linux uses 4 KB
  pages unless asked for 2 MB transparent huge pages. `OrderBook` trades
  memory for speed (dense price-level windows) and touches more pages than
  `MapOrderBook`, so it may depend more on how many pages the CPU's address
  cache (TLB) covers. A `-thp` configuration runs the same binary with
  `GLIBC_TUNABLES=glibc.malloc.hugetlb=1`, so glibc's malloc asks the kernel
  for huge pages; nothing in the code changes. The run records the kernel's
  huge-page setting and samples `AnonHugePages` during every `-thp` run, as
  evidence that the memory was in fact backed by huge pages.
- Every round runs every configuration and both books in turn, so all
  share the same machine and the same moments of its load; ratios are
  compared within the job.

**Results (2026-12-23).** Two runs; numbers in
[BENCHMARKS.md](BENCHMARKS.md#on-linux-x86-64). Run 1 got an AMD EPYC
7763, run 2 an Intel Xeon Platinum 8370C; run 2 measured all four
configurations.
- Every run of every configuration was consistent and applied the day's
  363,118,215 book messages; the C++ tests passed with both compilers.
- On the real day `OrderBook` is 3.1–3.4× faster than `MapOrderBook`
  (3.09× run 1; 3.36×, 3.19×, 3.09×, 3.08× in run 2), against 4.4–4.6× on
  the M1. The baseline runs about as fast as on the M1; `OrderBook` gains
  less.
- Huge pages were in effect (about 670 MB of `OrderBook`'s memory) and made
  both books 16–20% faster, so the page size does not explain the gap; nor
  does the compiler. The difference is attributed to the hardware (core
  width, L1 size), without a cache-miss count.
- The generated flow differs slightly between macOS and Linux for the same
  seed (the standard library's distributions are implementation-defined),
  so its checksum differs from the M1's; within each platform every
  implementation agrees.


## D-025 · Several cores: the books split by instrument
**Date:** 2026-12-25 · **Status:** accepted

**Context.** The replay of a NASDAQ day (D-020) runs on one thread: about
52 s for the whole day on the M1, of which about 32 s are the books and the
rest reading, decompressing and decoding the file. Every book message names
its instrument's locate code and changes only that instrument's book, so the
books are independent of each other.

**Decision.** Split the books into shards by locate code, one
`itch::Replay` per shard, each applied on its own thread with nothing shared
(`cpp/include/alphaloop/itch_sharded.hpp`). Inside a shard the messages keep
the feed's order, so every book goes through exactly the states it goes
through on one thread.
- **Plan.** Instruments sorted by message count, largest first, each to the
  shard with the fewest messages so far. The counts come from a counting pass
  over the day (`itch_parallel --write-counts`); a live system would use the
  previous day's. `locate % shards` is kept as the simple alternative.
- **Two ways to run it.**
  - *Books alone*: as `itch_bench`, the day is decoded in chunks of 2,000,000
    book messages, untimed, routed to their shards as they are decoded; only
    the parallel apply is timed. This measures how the books scale.
  - *Pipeline*: the whole day. The calling thread reads and decodes; one
    worker per shard applies, fed in batches of 65,536 messages through
    bounded queues (8 batches), so decoding and the books run at the same
    time.
- **Correct means identical.** A sharded run counts only if every
  instrument matches the single-threaded replay. `BookTrace` hashes, per
  instrument, the best bid and ask with their sizes and the order count after
  every message; with `--verify`, `itch_parallel` replays the day on one
  thread alongside and compares every instrument's hash, message count and
  final depth, and the summed counts.
- **Not merged.** The peak of live orders over all books at one instant
  depends on the interleaving between instruments; a sum of the shards'
  peaks is not the day's peak, so sharded results leave it out. The
  single-threaded replay still reports it.

**Alternatives.**
- One shared set of books with locks: every message would take a lock, and
  the work splits by instrument anyway. Rejected.
- Decoding in parallel too (find the message boundaries first, then decode
  pieces of the file on several threads): would lift the whole-day ceiling
  set by decoding, at the cost of a second pass and more code. Not done; the
  results below show where that ceiling is.

**Checks.** Unit tests (`ItchSharded/*`, `ShardPlan.*`, `BatchQueue.*`):
random days with every message type and every kind of message that does not
land, against the single-threaded replay, for 1, 2, 3, 4 and 8 shards, both
plans and both books, applied routed on one thread, in parallel chunks and
through the pipeline (batches of 1, 7 and 4,096). A new CI job runs them under
ThreadSanitizer. On the real day, eight configurations matched the
single-threaded replay on every one of its 8,695 instruments.

**Results (2026-12-25).** 30 January 2019, M1 on AC power, three rounds;
numbers in [BENCHMARKS.md](BENCHMARKS.md#on-several-cores).
- Books alone: 32.1 s on one thread; **3.28× on 4 threads**, 4.63× on 8 (the
  M1's other four cores are efficiency cores).
- Whole day: 48.8 s on one thread; **2.35× with the pipeline** (20.7 s), the
  same with 2, 4 or 8 book threads. The decoding thread is the limit: reading
  and decoding alone take 16.3 s, about 19 s with routing into batches.
- Reusing the emptied batches instead of allocating one per batch made the
  pipeline about 6% faster (22.0 s to 20.7 s, two sessions).

## D-026 · Order records for a queue-position study
**Date:** 2026-12-28 · **Status:** accepted

**Context.** The replay rebuilds every queue in the order NASDAQ keeps it
(D-021: 99.6–99.9% of executions hit the first order at the best). A study of
what a place in the queue is worth needs, for each order, where it joined and
what happened to it, which the replay computes and then forgets.

**Decision.** A second handler around `itch::Replay`, in two passes over the
day (`cpp/include/alphaloop/itch_queue.hpp`, `cpp/tools/itch_queue.cpp`).
- **Which orders.** Pass 1 ranks instruments by executions (E and C) in market
  hours, between the system events Q and M. Pass 2 follows every order on the
  N most active from its add, and writes a record for each displayed add (A
  or F) at its side's best price or better, from 30 minutes after the open to
  30 minutes before the close. Taking the window from the system events, not
  the clock, keeps half days right. The chosen instruments are listed with
  their issue classification and ETP flag from the stock directory, so a
  later step can tell funds from common stocks without another pass.
- **What a record holds.** Shares, price, the best on both sides when added;
  orders and shares ahead, their mean age (per order and per share) and their
  attributed shares; the outcome (filled, cancelled, replaced, open) and its
  time; filled shares; the first fill's time and the midpoint just before it,
  then 1, 10 and 60 seconds after it.
- **Midpoints without a second pass.** A target time is resolved at the
  instrument's first message after it, before that message is applied: the
  book has not changed since. The close resolves the rest; a target after it
  is left empty. A record is written when its order has left the book and its
  midpoints are known, so memory holds only live records.
- **Replace.** The exchange moves a replaced order to the back of the queue;
  the new reference's age starts at the replace and keeps its attribution.
- **Format.** Fixed 104-byte records behind a 16-byte header (magic, version,
  size), gzip level 1, read by a fixed numpy dtype. The byte offsets are
  tested on both sides.

**Alternatives.**
- Write every event and rebuild in Python: the replay already holds the
  queues; Python would rebuild them, slower, from tens of gigabytes.
- Midpoints from a stored quote series: one more file per day, larger than
  the records.

**Consequences.** The study's statistics run in Python on the records. The
replay itself is unchanged; its counts are checked against a plain replay.
