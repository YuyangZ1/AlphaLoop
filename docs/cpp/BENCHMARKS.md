# C++ Engine — Benchmark History

Every benchmark run worth keeping is recorded here, so the effect of each
optimization can be compared with earlier versions. Rows are never edited;
newer rows go on top.

## Environment

Linux x86-64 results have their own section, [On Linux x86-64](#on-linux-x86-64).
Everything else:

Apple M1 (8 cores), 8 GB RAM, macOS 14.5, on AC power · Apple Clang 16 ·
CMake Release: `-O3 -DNDEBUG -std=c++17 -arch arm64` (no `-march`/LTO).

## Method

Tool: `cpp/bench/bench_main.cpp` (`engine_bench`). Workload generator:
`cpp/bench/order_flow.hpp`.

```bash
cd cpp
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release -DALPHALOOP_BUILD_BENCH=ON
cmake --build build -j
./build/engine_bench --impl all --runs 5     # map | opt | opt-buf | all
```

**Workload `realistic` (seed 42).**
- Untimed setup: 10,000 passive limit orders, then 200,000 warm-up operations so the book reaches steady state.
- Timed stream: 2,000,000 operations — 45% limit orders, 8% market orders, 47% cancels.
- Limit prices sit near the touch (geometric distance, p = 0.2); offset 0 is marketable, so some limit orders trade on arrival.
- Mid price random-walks one tick every 500 operations.
- Cancels hit a live order with probability depth / 10,000, otherwise any id (filled, cancelled or unknown). Measured resting depth during the timed stream: **min 1,629 · mean 2,555 · max 2,960**.

**Measurements.** Each run uses a fresh book with the same setup. Throughput: one
clock read around the whole stream. Latency: a clock read around every
operation. 5 runs per implementation; every figure is the median across runs.

**Precision and noise.**
- `steady_clock` on M1 advances in steps of **41.67 ns** (24 MHz counter), so latency percentiles are quantized to multiples of ~41.7 ns, and each per-op figure includes the cost of reading the clock. Throughput has no such limit.
- Noise floor: before any optimization, `MapOrderBook` and `OrderBook` were identical code; their throughput differed by up to **3%** between runs. Changes smaller than that are not claimed as improvements.
- `max` latency is dominated by OS scheduling (tens of µs) and is not used for comparisons; p99.9 is the tail metric.

## Results

`OrderBook` rows record each optimization step in order (O1 → O4); every step
was benchmarked in two back-to-back 5-run sessions alongside `MapOrderBook`,
whose throughput stayed at 11.5–11.7 M ops/s across all sessions. Every run of
every implementation produced the same trade checksum (25,677,870), so all
rows process identical work. Design rationale for each step: D-008 to D-012
in [DECISIONS.md](DECISIONS.md).

| Date | Commit | Implementation | Throughput (M ops/s) | p50 | p99 | p99.9 | Submit p99 | Cancel p99 | Notes |
|---|---|---|---:|---:|---:|---:|---:|---:|---|
| 2026-12-05 | stage 3 (final) | `OrderBook`, buffered submit | **47.41** | 41 ns | **84 ns** | **125 ns** | 84 ns | 42 ns | Confirmation run of the committed code; MapOrderBook 11.53, return API 27.96 (p99 250) |
| 2026-12-05 | stage 3 · O4 | `OrderBook`, buffered submit | 47.43 · 47.68 | 41 ns | 83–84 ns | 125 ns | 84 ns | 42 ns | Caller reuses one trade vector: **4.1× baseline throughput, 6.3× lower p99.9** |
| 2026-12-05 | stage 3 · O4 | `OrderBook`, returning submit | 28.81 · 28.29 | 41 ns | 209 ns | 292 ns | 250 ns | 42 ns | Returning API now wraps the buffered one; within noise of O3 (p99 moves by one clock step, 209 ↔ 250) |
| 2026-12-05 | stage 3 · O3 | `OrderBook` | 27.95 · 27.50 | 41 ns | 250 ns | 292 ns | 250 ns | 42 ns | Flat open-addressing order-id index (`FlatIdMap`); cancel p50 below clock resolution (0 ns) |
| 2026-12-05 | stage 3 · O2 | `OrderBook` | 18.22 · 18.19 | 42 ns | 375 ns | 541 ns | 417 ns | 84 ns | Tick-indexed price-level array per side |
| 2026-12-05 | stage 3 · O1 | `OrderBook` | 14.93 · 14.99 | 42 ns | 417 ns | 584 ns | 459 ns | 125 ns | Pooled order nodes + index-linked FIFO per level |
| 2026-12-05 | 5a7e9ac + bench | `MapOrderBook` (baseline) | 11.35 · 11.68 | 42 ns | 542 ns | 792 ns | 625 ns | 125–166 ns | Two back-to-back 5-run sessions |

### Summary: baseline → final

| Metric | `MapOrderBook` | `OrderBook` (buffered) | Change |
|---|---:|---:|---:|
| Throughput | 11.5 M ops/s | 47.4 M ops/s | 4.1× |
| p99 latency | 542 ns | 84 ns | 6.5× lower |
| p99.9 latency | 792 ns | 125 ns | 6.3× lower |
| Submit p99 | 625 ns | 84 ns | 7.4× lower |
| Heap allocation in the hot path | 61.2% of samples | 0.0% | removed |

Latency figures near the bottom of the range are within a few clock steps
(41.7 ns each) and include the clock read itself, so ratios at p50 are not
meaningful; throughput and the tail percentiles are the reliable comparisons.

### Book storage for real data (D-019): A/B against `main`

Step 3 of the ITCH work replaced `OrderBook`'s growing tick array with a
window around the best price, a bitmap and a map for far levels. On 2026-12-16
the machine ran about 40% slower than on 2026-12-05 for every implementation,
`MapOrderBook` included, so the new build was compared only with a build of
`main` (08ed3ea), run alternately in one session: 3 rounds of
`--impl all --runs 5` each. Figures are the medians of the three rounds.

| Implementation | `main` (M ops/s) | Step 3 (M ops/s) | p99 · p99.9 (both) | Trade checksum |
|---|---:|---:|---:|---|
| `OrderBook`, buffered submit | 29.60 | 29.61 | 125 · 208–209 ns | 25,677,870 (both) |
| `OrderBook`, returning submit | 16.97 | 17.45 | 375 · 459–500 ns | 25,677,870 (both) |
| `MapOrderBook` | 7.17 | 7.24 | 875 · 1,250–1,292 ns | 25,677,870 (both) |

No change on generated flow, where every order is near the touch: the new
storage takes the same path there. Throughput on the real day is measured in
step 6.

## On the real day (NASDAQ ITCH)

Step 6 of the ITCH work: the books alone on the whole of 30 January 2019, the
363,118,215 book messages that the replay (D-020) applies across 8,695
instruments, with up to 1,742,866 orders resting at once. Window choice: D-022.

**Method.** Tool: `cpp/bench/itch_bench.cpp` (`itch_bench`).

```bash
./build/itch_bench data/itch/01302019.NASDAQ_ITCH50.gz [--book opt|map] [--window N] [--latency]
```

- The day is decoded in chunks of 2,000,000 book messages into a buffer (224 MB), untimed; each chunk is then applied to the books through `itch::Replay`, timed. Reading, decompression and decoding are left out; dispatch to the instrument's book is included.
- Throughput: one clock read around each chunk. Latency, in separate runs (`--latency`): a clock read around every message, into 1 ns histograms by message type. The per-message clock reads cost about 5 s over the day, so throughput figures come from runs without `--latency`.
- Every run ends with the replay's checks (no message that did not land, no order left, every book empty): all runs below are consistent.
- Peak memory is the process's maximum resident set, buffer included. It varies by 100 MB or more between sessions with the rest of the machine; compare within a session.
- On AC power, with a browser and an editor open. Each configuration ran 3 times, alternating with the others; figures are the medians.

**Session 1 (2026-12-18): window sizes and the baseline.** Five configurations, three rounds.

| Book | Window | Books alone (median) | Runs | M messages/s | ns per message | Window moves | Peak memory |
|---|---:|---:|---|---:|---:|---:|---:|
| `OrderBook` | 256 | 35.06 s | 34.26 · 35.06 · 36.87 | 10.36 | 96.6 | — | 519–623 MB |
| `OrderBook` | 1,024 | **31.17 s** | 30.40 · 31.17 · 31.33 | **11.65** | **85.8** | 718,131 | 720–728 MB |
| `OrderBook` | 4,096 | 31.64 s | 30.55 · 31.64 · 32.03 | 11.48 | 87.1 | 69,714 | 1,131–1,149 MB |
| `OrderBook` | 16,384 | 33.31 s | 31.47 · 33.31 · 33.76 | 10.90 | 91.7 | — | 1,315–1,349 MB |
| `MapOrderBook` | — | 142.91 s | 138.98 · 142.91 · 143.02 | 2.54 | 393.6 | — | 445–479 MB |

Whole run, with reading and decoding: 50–57 s for `OrderBook`, 158–163 s for
`MapOrderBook`. On the real day `OrderBook` is **4.6× faster** than the
baseline (142.91 / 31.17 s).

**Session 2 (2026-12-18): 1,024 · 2,048 · 4,096.** Session 1 left the fastest
window somewhere between 1,024 and 4,096; window sizes are powers of two, so
2,048 is the only one in between. Three rounds, alternating.

| Window | Books alone (median) | Runs | M messages/s | Window moves | Peak memory |
|---:|---:|---|---:|---:|---:|
| 1,024 | 30.67 s | 30.41 · 30.67 · 32.70 | 11.84 | 718,131 | 815–826 MB |
| 2,048 | 31.24 s | 30.27 · 31.24 · 31.36 | 11.62 | 96,874 | 968–988 MB |
| 4,096 | 30.70 s | 30.59 · 30.70 · 30.72 | 11.83 | 69,714 | 1,128–1,218 MB |

The three are within 2% of each other, less than the spread of one window's
own runs: between 1,024 and 4,096 the speed is flat. Below it a small window
moves too often (256); above it the window's memory stops fitting the caches
(16,384).

**Latency per message (ns).** One `--latency` run each, sessions 1 and 2.
Values are multiples of the 41.67 ns clock step and include one clock read.

| Message | `OrderBook` 1,024 p50 · p99 · p99.9 · p99.99 | `OrderBook` 4,096 p50 · p99 · p99.9 · p99.99 | `MapOrderBook` p50 · p99 · p99.9 · p99.99 |
|---|---:|---:|---:|
| Add (164.7 M) | 42 · 292 · **750** · **3,125** | 42 · 334 · 1,333 · 8,000 | 250 · 1,042 · 1,459 · 4,292 |
| Execute (8.1 M) | 42 · 542 · 875 · 4,958 | 83 · 625 · 1,583 · 6,834 | 375 · 1,625 · 2,084 · 4,166 |
| Execute at price (0.16 M) | 42 · 500 · 667 · 1,917 | 42 · 583 · 1,125 · 2,959 | 167 · 1,458 · 1,916 · 3,708 |
| Cancel (4.7 M) | 42 · 417 · 959 · 1,791 | 42 · 459 · 834 · 2,750 | 125 · 1,208 · 1,666 · 2,917 |
| Delete (158.3 M) | 83 · 542 · 1,042 · 2,875 | 83 · 625 · 1,541 · 6,458 | 333 · 1,458 · 2,000 · 4,167 |
| Replace (27.2 M) | 125 · 875 · 1,708 · 3,084 | 125 · 625 · 2,042 · 7,541 | 542 · 1,667 · 2,291 · 5,417 |

2,048 (session 2): add 42 · 292 · 875 · 4,916; delete 83 · 542 · 1,000 · 4,042.

**What the latency says.**
- With a 4,096-level window the slowest 0.01% of adds, deletes and replaces were slower than the baseline's (add: 8,000 vs 4,292 ns), although every lower percentile was faster.
- Two rare events could explain that tail: a window move, and a side's first order, which allocates and zeroes its window (4,096 levels × 16 bytes = 64 KB). The windows separate them: 1,024 moves ten times as often (718,131 vs 69,714) and allocates a quarter as much. Its tail is the shortest of the three (add p99.99 3,125 ns; 2,048: 4,916; 4,096: 8,000), so the tail follows the allocation, not the moves.
- At 1,024 levels `OrderBook` is faster than `MapOrderBook` for every message type up to p99.9, and at p99.99 for all but executions (4,958 vs 4,166 ns; 8.1 M messages, so about 800 of them).

**Against generated flow.** `engine_bench` in session 1, same machine
(`--impl all --runs 5`):

| Flow | `OrderBook` (buffered) | `MapOrderBook` | Ratio |
|---|---:|---:|---:|
| Generated (one book, ~2,555 resting orders) | 48.29 M ops/s | 11.91 M ops/s | 4.1× |
| The real day (8,695 books, up to 1.74 M orders) | 11.65 M messages/s | 2.54 M messages/s | 4.6× |

The real day runs about four times slower per operation for both books: its
orders and levels are spread over 8,695 books that do not fit in the caches,
where the generated book does. The advantage of `OrderBook` does not shrink.
Generated-flow throughput is back at the 2026-12-05 level (47.4); the
machine-wide slowdown recorded on 2026-12-16 was the machine, not the code.

**The default window is now 1,024 (D-022).** A/B on generated flow, the
4,096 build against the 1,024 build, three alternating rounds of
`--impl all --runs 5`, medians:

| Implementation | 4,096 (M ops/s) | 1,024 (M ops/s) | p99 · p99.9 (both) | Trade checksum |
|---|---:|---:|---:|---|
| `OrderBook`, buffered submit | 48.29 | 48.03 | 84 · 125 ns | 25,677,870 (both) |
| `OrderBook`, returning submit | 27.37 | 28.09 | 209–250 · 292 ns | 25,677,870 (both) |
| `MapOrderBook` | 11.91 | 11.89 | 541 · 750 ns | 25,677,870 (both) |

Both within the 3% noise floor: generated orders stay near the touch, inside
either window.

## Across twenty NASDAQ days

Every public TotalView-ITCH 5.0 day that fits on the disk, chosen by D-023's
rule before any was processed: 20 days from 2019 to 2026,
11,079,320,637 book messages in all. Run on 2026-12-20 to 2026-12-22 by
`scripts/itch_days.py`; per-day JSON kept local under
`data/itch/derived/days/`.

**Method.** The same tools and settings as above: `OrderBook` at the default
window (1,024 levels) and `MapOrderBook`, books alone, three runs each,
alternating, median. Every replay, audit and benchmark run exited 0; every
audit ran with the shadow book.

| Day | Book messages | Books | Peak resting orders | First at the best, market hours | Book comparisons | Differences | `OrderBook` (s) | `MapOrderBook` (s) | Speed-up |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 2019-01-30 | 363,118,215 | 8,695 | 1,742,866 | 99.912% | 120,364 | 0 | 31.0 | 135.4 | 4.37× |
| 2019-03-27 | 417,247,370 | 8,693 | 1,824,618 | 99.924% | 118,438 | 0 | 35.5 | 161.6 | 4.55× |
| 2019-07-30 | 276,789,789 | 8,841 | 1,964,977 | 99.931% | 123,739 | 0 | 34.1 | 170.3 | 5.00× |
| 2019-08-30 | 305,105,310 | 8,826 | 1,958,237 | 99.924% | 119,543 | 0 | 39.8 | 198.7 | 4.99× |
| 2019-10-18 | 296,949,353 | 8,869 | 1,857,915 | 99.903% | 119,918 | 0 | 42.2 | 195.3 | 4.63× |
| 2019-10-30 | 288,464,117 | 8,872 | 1,824,830 | 99.916% | 120,056 | 0 | 25.5 | 115.9 | 4.55× |
| 2019-12-30 | 263,241,937 | 8,892 | 1,924,078 | 99.814% | 120,435 | 0 | 24.2 | 102.0 | 4.22× |
| 2020-01-30 | 417,219,234 | 8,900 | 1,925,638 | 99.871% | 124,133 | 0 | 38.0 | 165.1 | 4.35× |
| 2021-07-13 | 451,695,607 | 10,888 | 4,834,685 | 99.726% | 158,786 | 0 | 39.7 | 181.6 | 4.57× |
| 2021-08-13 | 360,061,407 | 11,042 | 4,927,799 | 99.604% | 160,860 | 0 | 34.4 | 151.8 | 4.41× |
| 2025-11-28 | 343,399,559 | 12,056 | 5,104,025 | 99.786% | 167,079 | 0 | 37.2 | 145.1 | 3.90× |
| 2025-12-08 | 637,004,525 | 12,085 | 5,271,230 | 99.766% | 203,661 | 0 | 68.8 | 271.5 | 3.95× |
| 2025-12-09 | 577,063,015 | 12,090 | 5,291,652 | 99.874% | 203,826 | 0 | 63.1 | 245.8 | 3.90× |
| 2025-12-10 | 833,317,160 | 12,094 | 5,244,341 | 99.833% | 203,826 | 0 | 92.9 | 364.2 | 3.92× |
| 2025-12-11 | 761,816,660 | 12,118 | 5,317,032 | 99.831% | 204,156 | 0 | 82.9 | 327.8 | 3.95× |
| 2025-12-12 | 909,958,826 | 12,119 | 5,269,789 | 99.801% | 204,336 | 0 | 99.9 | 395.7 | 3.96× |
| 2025-12-16 | 841,388,770 | 12,124 | 5,159,017 | 99.868% | 204,385 | 0 | 92.2 | 365.4 | 3.96× |
| 2025-12-17 | 926,678,537 | 12,134 | 5,160,323 | 99.747% | 204,849 | 0 | 140.1 | 620.4 | 4.43× |
| 2025-12-18 | 862,022,828 | 12,145 | 5,230,632 | 99.893% | 204,883 | 0 | 96.6 | 368.1 | 3.81× |
| 2026-05-15 | 946,778,418 | 12,630 | 5,496,756 | 99.836% | 212,993 | 0 | 107.9 | 419.1 | 3.88× |

**What it shows.**
- `OrderBook` is **3.81× to 5.00×** faster than the `std::map` baseline on
  every day. On the 2019–2021 days (8,700–11,000 books, up to 4.9M resting
  orders) it is 4.22–5.00×; on the 2025–2026 days (12,000+ books, up to 5.5M
  resting orders, up to 947M book messages) 3.81–4.43×, mostly about 3.9×.
- **30 January 2019 rerun: 4.37×**, against 4.58× (31.17 s and 142.91 s) in
  session 1. `OrderBook` took the same time (31.0 s); the baseline was faster
  in this session (135.4 s). The ratio is a session's measurement; the range
  across days is the figure to quote.
- 2025-12-17 ran with the machine short of memory (swap nearly full):
  both books took longer than on neighbouring days; its ratio, 4.43×, is the
  high end of the recent days. Single runs vary up to 1.6× under that load
  (2026-05-15 baseline: 410, 419 and 658 s), which the median absorbs.
- Why the recent days gain less was not measured separately. They carry
  more books and more resting orders, which raises both books' cost per
  message.

## On several cores

The replay of a day with the books split across threads by instrument
(D-025, `cpp/include/alphaloop/itch_sharded.hpp`), on 30 January 2019.
Tool: `cpp/bench/itch_parallel.cpp`; runs by `scripts/itch_parallel_bench.py`,
per-run JSON kept local under `data/itch/derived/parallel/`.

```bash
itch_parallel DAY.gz --write-counts counts.txt     # messages per instrument, for the plan
python -m scripts.itch_parallel_bench --file DAY.gz --counts counts.txt
```

**Method.**
- Apple M1 (4 performance and 4 efficiency cores), 8 GB, on AC power, low-power
  mode off, Release build as above. Docker and the heavy browser tabs closed;
  a macOS background indexing process (`knowledgeconstructiond`) was using
  about one core during the second session.
- Plan: instruments by message count, largest first, each to the least-loaded
  shard. The day's largest instrument has 3,448,973 of its 363,118,215 book
  messages (0.95%), so 8 shards can be even.
- *Books alone*: as `itch_bench`, chunks of 2,000,000 messages decoded
  untimed and routed to their shards; only the parallel apply is timed. One
  thread runs the same code without starting a thread.
- *Whole day*: `serial` reads, decodes and applies on one thread with no
  queues; `pipeline` decodes on one thread and applies on N worker threads
  (batches of 65,536 messages, queues of 8 batches, emptied batches handed
  back for reuse).
- Each round runs every configuration once in turn, 15 s apart; three rounds;
  medians. A speed-up compares runs of the same session.
- Every run consistent: every message lands, every book empty at the end.
  Separate `--verify` runs (2, 4 and 8 shards; both plans; both books;
  books alone and pipeline) matched the single-threaded replay on every one
  of the day's 8,695 instruments (D-025).

**Books alone** (session 1, 2026-12-25):

| Threads | Median (s) | Runs (s) | Speed-up | Busiest shard / mean |
|---:|---:|---|---:|---:|
| 1 | 32.14 | 31.28 · 32.14 · 32.18 | 1.00× | 1.000 |
| 2 | 17.20 | 17.20 · 17.12 · 18.47 | 1.87× | 1.004 |
| 4 | 9.81 | 9.59 · 9.81 · 11.01 | **3.28×** | 1.013 |
| 8 | 6.94 | 6.64 · 7.02 · 6.94 | **4.63×** | 1.083 |

**Whole day** (session 2, 2026-12-25, after batches were reused):

| Configuration | Median (s) | Runs (s) | Speed-up |
|---|---:|---|---:|
| serial, one thread | 48.83 | 49.79 · 48.77 · 48.83 | 1.00× |
| pipeline, 1 book thread | 32.80 | 34.45 · 32.64 · 32.80 | 1.49× |
| pipeline, 2 book threads | 21.10 | 21.10 · 21.14 · 21.09 | 2.31× |
| pipeline, 4 book threads | 20.81 | 20.78 · 20.97 · 20.81 | **2.35×** |
| pipeline, 8 book threads | 20.74 | 20.62 · 20.74 · 20.96 | 2.35× |

Session 1 measured the pipeline before batches were reused: 22.0–22.9 s
against a serial median of 52.23 s (2.29–2.37×). Reuse made the pipeline
about 6% faster; the serial run was also faster in session 2, so the ratio
barely moved.

**What it shows.**
- **The books scale.** 3.28× on the four performance cores (82% of linear),
  4.63× with the efficiency cores added. One thread through the sharded code
  takes 32.1 s, as `itch_bench` does (31.0–31.2 s): splitting costs nothing
  on one thread. The plan keeps the shards within 1–8% of each other.
- **The whole day is held by decoding.** Reading, decompressing and decoding
  alone take 16.3 s (three runs: 16.44, 16.27, 16.22 s); routing the messages
  into batches brings the decoding thread to about 19 s, and running it next
  to the book threads, which share the memory system, to about 21 s. Two book
  threads already keep up with it, so more do not help: 2.35× is about 90% of
  what this design allows. Going further needs decoding on several threads
  (D-025, alternatives).
- Times on this fanless machine drift with heat (serial 50.2, 52.2, 54.9 s in
  session 1's three rounds), which the alternating order spreads over all
  configurations.

## On Linux x86-64

Every figure above is from the Apple M1. To see whether the result holds on
the kind of machine exchange systems run on, the same benchmarks ran on
GitHub-hosted Linux x86-64 runners (D-024), through
`.github/workflows/bench-linux.yml`. A run downloads 30 January 2019 onto
the runner and checks every run applied its 363,118,215 book messages
consistently; the raw results are workflow artifacts.

**Machines.** A hosted runner is a shared virtual machine (Microsoft Azure,
4 vCPUs on 2 cores, 16 GB, Ubuntu 24.04, glibc 2.39); the CPU model is not
fixed, and the two runs got different ones. Both build Release with the
project's default flags (`-O3 -DNDEBUG`, no `-march`).

| Run | Date | CPU | L1d · L2 per core, L3 | Compilers |
|---|---|---|---|---|
| 1 | 2026-12-23 | AMD EPYC 7763 | 32 KB · 512 KB, 32 MB | GCC 13.3 |
| 2 | 2026-12-23 | Intel Xeon Platinum 8370C, 2.8 GHz | 48 KB · 1.25 MB, 48 MB | GCC 13.3, Clang 18.1 |
| M1 (above) | — | Apple M1, performance cores | 128 KB · 12 MB shared | Apple Clang 16 |

**Method.** As on the M1: books alone, three rounds, `OrderBook` and
`MapOrderBook` alternating, medians; `engine_bench --impl all --runs 5` in
three rounds. In run 2 every round runs four configurations and both books
in turn: GCC and Clang, each with and without transparent huge pages
(`-thp`: glibc's malloc asks for 2 MB pages instead of 4 KB; no code
change). Every run of every configuration was consistent and applied
363,118,215 messages; within each run, every implementation produced the
same generated-flow trade checksum (25,628,604).

**The real day, 30 January 2019.**

| Run | Configuration | `OrderBook` | Runs | `MapOrderBook` | Runs | Speed-up |
|---|---|---:|---|---:|---|---:|
| 1 | GCC | 55.22 s | 54.75 · 55.22 · 56.17 | 170.70 s | 170.70 · 168.39 · 171.00 | **3.09×** |
| 2 | GCC | 48.25 s | 49.62 · 48.25 · 48.20 | 162.24 s | 166.32 · 162.24 · 161.67 | **3.36×** |
| 2 | GCC, huge pages | 40.71 s | 41.38 · 40.71 · 39.99 | 130.03 s | 131.72 · 130.03 · 129.54 | **3.19×** |
| 2 | Clang | 54.67 s | 54.75 · 53.89 · 54.67 | 169.19 s | 174.08 · 169.19 · 169.05 | **3.09×** |
| 2 | Clang, huge pages | 44.49 s | 44.49 · 44.50 · 44.42 | 136.88 s | 136.30 · 140.21 · 136.88 | **3.08×** |
| M1 | Apple Clang | 31.0–31.2 s | (above) | 135.4–142.9 s | (above) | 4.37–4.58× |

Peak memory: `OrderBook` 711 MB (725 MB with huge pages), `MapOrderBook`
372 MB (375 MB). With huge pages the kernel backed about 670 MB of
`OrderBook`'s memory and 356 MB of `MapOrderBook`'s with 2 MB pages
(`AnonHugePages`, 0 before each run).

**Generated flow.** The workload draws from the standard library's random
distributions, whose algorithms differ between libc++ (macOS) and libstdc++
(Linux), so the same seed gives a slightly different order flow (resting
orders mean 2,574 against 2,555); compare ratios, not checksums, with the M1.

| Run | Configuration | `MapOrderBook` (M ops/s) | `OrderBook`, returning | `OrderBook`, buffered | Buffered over baseline |
|---|---|---:|---:|---:|---:|
| 1 | GCC | 13.00 | 26.47 | 32.86 | 2.53× |
| 2 | GCC | 13.36 | 25.95 | 31.55 | 2.36× |
| 2 | GCC, huge pages | 13.63 | 27.28 | 33.42 | 2.45× |
| 2 | Clang | 14.75 | 27.76 | 32.40 | 2.20× |
| 2 | Clang, huge pages | 14.98 | 29.08 | 33.96 | 2.27× |
| M1 | Apple Clang | 11.5 | 28.0 | 47.4 | 4.1× |

**Latency on the day, run 1 (GCC), ns.** One `--latency` run per book;
`steady_clock` here reads in about 20–30 ns, finer than the M1's 41.67 ns step.

| Message | `OrderBook` p50 · p99 · p99.9 | `MapOrderBook` p50 · p99 · p99.9 |
|---|---:|---:|
| Add | 160 · 551 · 1,102 | 431 · 1,483 · 2,455 |
| Delete | 210 · 872 · 1,473 | 521 · 1,853 · 2,775 |
| Replace | 250 · 1,403 · 2,455 | 721 · 2,114 · 4,058 |
| Execute | 200 · 852 · 1,202 | 491 · 1,854 · 2,705 |

**What it shows.**
- On two x86-64 server CPUs, with two compilers, with and without huge
  pages, the rebuilt books give identical results to the message, and
  `OrderBook` is **3.1–3.4×** faster than the baseline on the real day.
- The ratio is lower than on the M1 (4.4–4.6×) because `OrderBook` gains
  less from these machines, not because the baseline is faster: the
  baseline takes about as long as on the M1 (130–171 s against 135–143 s),
  `OrderBook` takes 41–55 s against 31 s. The same holds on generated flow,
  where the book fits in the caches.
- Neither the compiler nor the page size explains the gap. GCC is somewhat
  faster than Clang for `OrderBook` (3.36× against 3.09×). Huge pages make
  **both** books 16–20% faster on the day, the baseline slightly more, so
  the ratio does not rise. What remains is the hardware: the M1 core is
  wider and its L1 data cache is 2.7–4× larger, which favours the dense,
  sequential layout of `OrderBook` more than the pointer-linked tree of the
  baseline. This last step is an explanation, not a measurement: cache
  misses were not counted.
- Huge pages are a free 16–20% for both books on a full day on Linux.

## In the browser (WebAssembly)

Informal comparison, outside the Results table above. The site's speed test
(`cpp/wasm/speed_test.hpp`, D-014) runs `engine_bench`'s default workload
through both books in WebAssembly, so the two can be compared on one machine.

**2026-12-06.** Apple M1, Node 22.17 (V8), Emscripten 4.0.10 `-O3`, against the
native Release build. 2M timed operations, seed 42. Five rounds, each running
native then WebAssembly back to back.

| Build | Baseline (`MapOrderBook`) | Optimized (`OrderBook`, buffered) | Optimized / baseline | Checksum |
|---|---:|---:|---:|---:|
| Native | 7.28 M ops/s | 29.40 M ops/s | 4.0× | 25,677,870 |
| WebAssembly | 9.51 M ops/s | 26.02 M ops/s | 2.7× | 25,677,870 |

Best of five rounds per cell. The machine was under background load (load
average ~5), so absolute values sit below the Results table (47.4M optimized)
and varied by up to 3× between rounds; best-of-N is the least load-affected
figure. All ten runs produced the same checksum: the browser runs exactly the
native workload and produces identical trades.

Observations:
- The optimized book in WebAssembly reached about 88% of native throughput.
- The baseline ran **faster** in WebAssembly than natively. A likely cause is the allocator: the baseline allocates on most operations (61% of native profile samples were in `malloc` / `free`), and Emscripten links its own small allocator in place of the macOS system allocator. Not profiled; recorded as a hypothesis.
- As a result, the optimized/baseline ratio is smaller in the browser (2.7× vs 4.0×). The site shows the in-browser ratio and labels it as measured on the visitor's device.

## Backtest kernel (Python module)

The C++ backtest kernel (D-015) against the Python reference it reproduces.
Both run the full pipeline for one parameter set: signal, monthly portfolio,
daily NAV and metrics.

**Workload.** The in-sample panel (375 trading days × 464 tickers), every
other parameter frozen as in `data/strategy/params_is.json`, 5 bps per side.
Grid: 12 lookbacks (1–12 months) × 8 selection sizes (5–50%) = 96 sets.

**Method.** `python -m scripts.bench_kernel`. Python: each of the first 24
sets of the grid timed separately, median reported. Kernel: the whole grid
through `kernel.sweep` (one panel built, then 96 runs), best of 5 sweeps,
divided by 96; the panel build is included. Python 3.13, pandas 2.2.3,
numpy 2.5.5; kernel built by `scripts/build_kernel.sh` (Release, `-O3`).
Apple M1, single thread. The machine was running desktop applications (load
average 4.5–11), so the runs vary; the table gives every run.

**2026-12-06 — final kernel.** Three runs of the benchmark, one after another:

| Run | Python, ms per set | Kernel, ms per set | Speed-up |
|---|---:|---:|---:|
| 1 | 106.76 | 0.411 | 260× |
| 2 | 90.77 | 0.407 | 223× |
| 3 | 109.27 | 0.716 | 153× |
| **Median of each column** | **106.76** | **0.411** | **260×** |

The README and the site use the medians: 107 ms and 0.41 ms per set, 39 ms
for the 96-set grid against about 10 s in Python. In every run the kernel's
Sharpe ratios equal the reference's to 8e-15.

**2026-12-06 — development steps.** Measured with the same script while the
kernel was being written, Python timed in the same run, so the ratios are
comparable within a row. Same load caveat.

| Step | Change | Kernel, ms per set | Python, ms per set | Speed-up |
|---|---|---:|---:|---:|
| 1 | Direct port: each window summed twice (mean, then squared deviations), returns stored day by day | 7.36 | 89.9 | 12× |
| 2 | Returns stored stock by stock, so a window is contiguous; missing-value check folded into the sum | 4.96 | 93.1 | 19× |
| 3 | Per-stock running sums built once per panel; every window is a subtraction | 0.42 | 104.3 | 248× |

Step 1 shows that the port alone, the same work in C++, gave 12×. Most of
the rest comes from doing less work: the reference computes every window for
every day and reads one row a month, the kernel computes the 19 month-end
rows it needs, each in constant time.

### Where the speed-up comes from: the ablation

The comparison above changes three things at once: the language, the window
method and the days on which signals are computed. The ablation separates
them (D-016). Each variant runs the whole pipeline for one parameter set:

| Factor | Levels |
|---|---|
| Language | pandas (the reference), numpy (vectorised, `backtest/vectorized.py`), C++ (the kernel) |
| Window method | pandas' rolling windows (updated incrementally); two-pass (each window summed, then its squared deviations: O(window) per window); running sums (prefix sums built once per panel: O(1) per window) |
| Signal days | every day, as the reference does; month-ends only |

The pandas variant with running sums (`pandas_prefix_signals`) is the
reference with one change: its windows are differences of cumulative sums
instead of `rolling`. The portfolio and NAV steps are the reference's own
code. It is what makes the first step of the chain below a one-factor change.

**Agreement first.** Before anything is timed, every variant runs all 96
sets on the real in-sample panel and must reproduce the reference: 0
differing picks over 664 rebalances and 75,269 positions for all 9 variants,
NAV within 3.7e-15.

**Method.** `python -m scripts.bench_ablation grid --rounds 9`. One thread
(`OMP`, `OPENBLAS`, `MKL`, `VECLIB` and `NUMEXPR` thread counts set to 1
before numpy loads). One warm-up round, then 9 rounds; within a round the
variants run in rotated order, so slow periods spread across them. Each cell
is the median of the 9 rounds, over all 96 sets, divided by 96. Stage times
are measured inside each run: signal, portfolio, NAV and metrics. Apple M1,
Python 3.13.9, pandas 2.2.3, numpy 2.5.5; load average 1.7–3.1.

Work that depends only on the panel is done once and kept out of the per-set
time: the running sums (pandas 5.4 ms, numpy 4.3 ms, C++ 2.3 ms per panel)
and the returns (numpy two-pass 1.6 ms). The reference, as written,
recomputes its returns inside every set; that work alone takes 1.1 ms, about
2% of its 56.9 ms, so leaving it in changes the first step below from 1.48×
to 1.51×.

**2026-12-15 — milliseconds per parameter set**

| Language | Windows | Signal days | Signal | Portfolio | NAV | **Total** | vs pandas |
|---|---|---|---:|---:|---:|---:|---:|
| pandas | rolling (incremental) | every day | 26.95 | 14.49 | 15.21 | **56.90** | 1× |
| pandas | running sums | every day | 8.46 | 13.95 | 15.06 | **37.66** | 1.5× |
| numpy | two-pass | every day | 81.56 | 0.31 | 0.29 | **82.23** | 0.7× |
| numpy | two-pass | month-ends | 5.20 | 0.30 | 0.34 | **5.88** | 9.7× |
| numpy | running sums | every day | 2.09 | 0.24 | 0.23 | **2.57** | 22× |
| numpy | running sums | month-ends | 0.18 | 0.22 | 0.26 | **0.672** | 85× |
| C++ | two-pass | every day | 44.21 | 0.11 | 0.04 | **44.49** | 1.3× |
| C++ | two-pass | month-ends | 2.45 | 0.09 | 0.04 | **2.61** | 22× |
| C++ | running sums | every day | 1.27 | 0.10 | 0.04 | **1.43** | 40× |
| C++ | running sums | month-ends | 0.07 | 0.10 | 0.04 | **0.211** | **270×** |

Across the 9 rounds, pandas, the two-pass rows on every day and C++ two-pass
stayed within 4% of their medians. The fast rows spread more, since a short
interruption weighs more on a 20–60 ms grid: numpy running sums on month-ends
−14% to +28%, production C++ −2% to +42% (one slow round). Between separate
runs, numpy rows moved by up to about 18%, C++ rows by under 4%.

**One change at a time.** The 270× splits into four steps that multiply:

| Step | From → to | The one change | Faster by |
|---|---|---|---:|
| 1 | pandas rolling → pandas running sums | window method, inside pandas | 1.51× |
| 2 | pandas → numpy, running sums, every day | language | 14.6× |
| 3 | numpy, every day → month-ends | days computed | 3.83× |
| 4 | numpy → C++, running sums, month-ends | language | 3.18× |
| | **Product** | | **270×** |

An earlier version of this table had three steps, its first from the pandas
reference straight to numpy with running sums (22×). That step changed the
language and the window method together; the pandas variant with running
sums was added to split it.

And the window method alone, same language and days:

| | Month-ends | Every day |
|---|---:|---:|
| numpy: two-pass ÷ running sums | 8.8× | 32× |
| C++: two-pass ÷ running sums | 12.4× | 31× |
| pandas: rolling ÷ running sums | — | 1.51× (signal step alone 3.2×) |

Findings:
- **Inside pandas, the window method matters little.** Rolling windows are already incremental, so running sums only make the signal step 3.2× faster (27.0 → 8.5 ms) and the whole set 1.5×. The portfolio and NAV steps, 29 ms of Python loops over dates, are untouched.
- **Leaving pandas is the largest single step, 14.6×.** With the same algorithm on the same days, the vectorised portfolio and NAV take 0.47 ms instead of 29.0 ms (62×), and the signal step 2.1 ms instead of 8.5 ms (4×).
- **Against a slow window method, the algorithm matters more than the language.** With two-pass windows, numpy on every day is slower than pandas (82 vs 57 ms) and C++ is only 1.3× faster. Switching to running sums makes either 8.8–32× faster; C++ over vectorised numpy, same algorithm and days, is 3.2×.
- **Computing rebalance days only** saves 3.8× once windows are cheap, and 14–17× with two-pass windows, where every skipped day skips a full window.

### Window length

The development table's step 3 claims each window costs the same at any
length. `python -m scripts.bench_ablation scaling` measures the signal step
alone on a synthetic panel big enough to see it: 2,520 days × 500 stocks
(116 month-ends), lookback and filter both set to the window length, median
of 5 rounds. numpy and C++ compute month-ends only; pandas computes every
day, as the reference does.

| Window (months) | 1 | 2 | 3 | 6 | 9 | 12 | 18 | 24 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| pandas rolling, every day, ms | 98.5 | 98.1 | 97.6 | 96.7 | 96.8 | 99.0 | 97.4 | 94.8 |
| pandas running sums, every day, ms | 66.8 | 66.4 | 67.0 | 65.7 | 64.9 | 64.6 | 64.5 | 64.2 |
| numpy two-pass, ms | 7.0 | 14.2 | 21.9 | 45.4 | 63.0 | 86.0 | 112.9 | 138.7 |
| numpy running sums, ms | 1.48 | 1.58 | 1.59 | 1.57 | 1.50 | 1.43 | 1.47 | 1.38 |
| C++ two-pass, ms | 2.9 | 6.1 | 10.4 | 21.0 | 35.1 | 48.0 | 73.3 | 96.8 |
| C++ running sums, ms | 0.81 | 0.81 | 0.79 | 0.74 | 0.71 | 0.68 | 0.62 | 0.57 |

Two-pass time grows in proportion to the window; running sums stay flat (they
fall slightly at long windows, where fewer month-ends have a full window).
pandas' rolling windows are flat as well, which confirms that they are
incremental: pandas' cost is in computing every day and in its Python loops,
not in the window length.

**A layout bug found here.** The first scaling run had C++ running sums at
2.2–2.5 ms, *slower* than numpy's 1.3–1.7 ms. The running sums were stored
stock by stock, each stock's 2,521 sums contiguous. A month-end reads one day
across all 500 stocks, so every read landed on a different cache line, 40 MB
of sums in all. Storing them day by day, so one day's sums for all stocks are
contiguous, made the C++ signal step 2.8–4.1× faster (0.58–0.80 ms) with
bit-identical results: 96 sweep metrics, 96 signal vectors and 10,480 NAV
points compared against the previous build, all equal. The two-pass windows
still read stock by stock, where that layout is the right one. D-016.

### Precision of running sums

Running sums buy speed with precision. The variance is computed as
`(Σr² − (Σr)²/n) / (n − 1)`; when the mean is large against the standard
deviation, the two terms nearly cancel. `python -m scripts.bench_ablation
precision` measures it: 252-day windows of returns with σ = 0.02 and a given
mean, at a given position in the series (the running sums grow with it),
against the exact variance computed in rational arithmetic (`fractions`).

| \|mean\| / sd | Position | Running sums | Shifted running sums | Two-pass |
|---:|---:|---:|---:|---:|
| 0 | 252 | 1.0e-15 | 1.7e-16 | 1.3e-16 |
| 0.05 | 2,520 | 1.4e-14 | 7.2e-15 | 6.9e-17 |
| 1 | 25,200 | 1.1e-13 | 3.6e-13 | 7.7e-17 |
| 10 | 25,200 | 1.4e-11 | 9.2e-14 | 6.3e-17 |
| 100 | 25,200 | 5.7e-10 | 9.8e-14 | 4.1e-17 |
| 1,000 | 2,520 | 1.7e-8 | 1.6e-13 | 3.7e-17 |
| 1,000 | 25,200 | 1.3e-7 | 3.8e-13 | 2.9e-17 |

Relative error of the variance. "Shifted" subtracts a constant near the mean
before summing. The two-pass method stays at the last bit; running sums lose
digits as the mean grows against the spread and as the sums grow along the
panel. On the real data the ratio is small, median 0.037 and largest 0.15
over all windows, and the running-sum signals agree with two-pass ones to
3.2e-15 (volatility 1.6e-15). For daily stock returns over a few years the
cancellation is harmless; for prices, cumulative series or decades of data,
a shifted sum or Welford's update would be needed.

## Profiles

Profiles are taken with macOS `sample` on the throughput loop only, attached
after flow generation. Each one decided the next optimization.

**2026-12-05 — `OrderBook` after O4, buffered submit**

| Share | Where |
|---:|---|
| **77.0%** | `OrderBook` code: `match` 36.6%, `cancel` 17.2%, `rest` 13.7%, rest of the book 9.5% |
| 20.4% | benchmark loop (operation dispatch, checksum) |
| **0.0%** | `malloc` / `free` |
| 2.6% | other |

No heap allocation remains in the hot path. Remaining time is the matching
logic itself; further gains would come from memory layout (node size,
prefetching) rather than removing work, and are not pursued in stage 3.

**2026-12-05 — `OrderBook` after O3**

| Share | Where |
|---:|---|
| 45.3% | `OrderBook` code |
| **41.5%** | `malloc` / `free` — almost entirely the `std::vector<Trade>` returned by each submit that trades |
| 13.2% | benchmark loop and other |

Led to O4: a submit overload that writes into a caller-owned buffer.

**2026-12-05 — `MapOrderBook`, throughput loop only** (macOS `sample`, 5 s,
4,214 samples, attached after flow generation):

| Share | Where |
|---:|---|
| **61.2%** | `malloc` / `free` |
| 25.2% | `MapOrderBook` matching, resting and cancel code |
| 5.4% | benchmark loop |
| 4.5% | `std::unordered_map` (order-id index) |
| 3.7% | other |

Allocation sources: one `std::list` node per resting order, one `std::map`
node per new price level, one `std::unordered_map` node per resting order, and
the `std::vector<Trade>` returned by each submit that trades.
