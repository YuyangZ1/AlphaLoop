# Benchmarks

How fast AlphaLoop's C++ engine and backtest kernel are, and how each figure was measured.

## Environment

Apple M1 (8 cores), 8 GB RAM, macOS 14.5 · Apple Clang 16 · CMake Release:
`-O3 -DNDEBUG -std=c++17`. Results on Linux servers are in
[On Linux x86-64](#on-linux-x86-64).

## Method

```bash
cd cpp
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release -DALPHALOOP_BUILD_BENCH=ON
cmake --build build -j
./build/engine_bench --impl all --runs 5
```

- **Workload.** 2,000,000 timed operations (45% limit orders, 8% market orders, 47% cancels) at about 2,500 resting orders, after 210,000 untimed set-up operations. Seed 42.
- **Throughput.** One clock read around the whole stream. **Latency.** One clock read around every operation. Every figure is the median of 5 runs.
- **Same work.** Every run of every implementation produces the same trade checksum (25,677,870).
- **Clock.** `steady_clock` on M1 advances in steps of **41.67 ns**, and each latency includes the clock read.

## Results

Each optimization removed the largest cost the profiler showed. Two figures
in a cell are two separate sessions.

| Date | Commit | Implementation | Throughput (M ops/s) | p50 | p99 | p99.9 | Submit p99 | Cancel p99 |
|---|---|---|---:|---:|---:|---:|---:|---:|
| 2026-12-05 | stage 3 (final) | `OrderBook`, buffered submit | **47.41** | 41 ns | **84 ns** | **125 ns** | 84 ns | 42 ns |
| 2026-12-05 | stage 3 · O4 | `OrderBook`, buffered submit | 47.43 · 47.68 | 41 ns | 83–84 ns | 125 ns | 84 ns | 42 ns |
| 2026-12-05 | stage 3 · O3 | `OrderBook` | 27.95 · 27.50 | 41 ns | 250 ns | 292 ns | 250 ns | 42 ns |
| 2026-12-05 | stage 3 · O2 | `OrderBook` | 18.22 · 18.19 | 42 ns | 375 ns | 541 ns | 417 ns | 84 ns |
| 2026-12-05 | stage 3 · O1 | `OrderBook` | 14.93 · 14.99 | 42 ns | 417 ns | 584 ns | 459 ns | 125 ns |
| 2026-12-05 | 5a7e9ac + bench | `MapOrderBook` (baseline) | 11.35 · 11.68 | 42 ns | 542 ns | 792 ns | 625 ns | 125–166 ns |

### Summary: baseline → final

| Metric | `MapOrderBook` | `OrderBook` (buffered) | Change |
|---|---:|---:|---:|
| Throughput | 11.5 M ops/s | 47.4 M ops/s | 4.1× |
| p99 latency | 542 ns | 84 ns | 6.5× lower |
| p99.9 latency | 792 ns | 125 ns | 6.3× lower |
| Submit p99 | 625 ns | 84 ns | 7.4× lower |
| Heap allocation in the hot path | 61.2% of samples | 0.0% | removed |

## On the real day (NASDAQ ITCH)

The books alone on the whole of 30 January 2019: the
363,118,215 book messages that the replay (D-020) applies across 8,695
instruments, with up to 1,742,866 orders resting at once. The day is decoded
first, untimed. Three runs per configuration, alternating; medians.

```bash
./build/itch_bench data/itch/01302019.NASDAQ_ITCH50.gz [--book opt|map] [--window N] [--latency]
```

**Price-level window and the baseline**

| Book | Window | Books alone (median) | Runs | M messages/s | ns per message | Window moves | Peak memory |
|---|---:|---:|---|---:|---:|---:|---:|
| `OrderBook` | 256 | 35.06 s | 34.26 · 35.06 · 36.87 | 10.36 | 96.6 | — | 519–623 MB |
| `OrderBook` | 1,024 | **31.17 s** | 30.40 · 31.17 · 31.33 | **11.65** | **85.8** | 718,131 | 720–728 MB |
| `OrderBook` | 4,096 | 31.64 s | 30.55 · 31.64 · 32.03 | 11.48 | 87.1 | 69,714 | 1,131–1,149 MB |
| `OrderBook` | 16,384 | 33.31 s | 31.47 · 33.31 · 33.76 | 10.90 | 91.7 | — | 1,315–1,349 MB |
| `MapOrderBook` | — | 142.91 s | 138.98 · 142.91 · 143.02 | 2.54 | 393.6 | — | 445–479 MB |

The default window is **1,024 levels** (D-022): the fastest configuration measured
here, **4.6×** the baseline.

**Latency per message (ns)**, from separate runs with a clock read around every message:

| Message | `OrderBook` 1,024 p50 · p99 · p99.9 · p99.99 | `OrderBook` 4,096 p50 · p99 · p99.9 · p99.99 | `MapOrderBook` p50 · p99 · p99.9 · p99.99 |
|---|---:|---:|---:|
| Add (164.7 M) | 42 · 292 · **750** · **3,125** | 42 · 334 · 1,333 · 8,000 | 250 · 1,042 · 1,459 · 4,292 |
| Execute (8.1 M) | 42 · 542 · 875 · 4,958 | 83 · 625 · 1,583 · 6,834 | 375 · 1,625 · 2,084 · 4,166 |
| Execute at price (0.16 M) | 42 · 500 · 667 · 1,917 | 42 · 583 · 1,125 · 2,959 | 167 · 1,458 · 1,916 · 3,708 |
| Cancel (4.7 M) | 42 · 417 · 959 · 1,791 | 42 · 459 · 834 · 2,750 | 125 · 1,208 · 1,666 · 2,917 |
| Delete (158.3 M) | 83 · 542 · 1,042 · 2,875 | 83 · 625 · 1,541 · 6,458 | 333 · 1,458 · 2,000 · 4,167 |
| Replace (27.2 M) | 125 · 875 · 1,708 · 3,084 | 125 · 625 · 2,042 · 7,541 | 542 · 1,667 · 2,291 · 5,417 |

### Queue audit

The feed names the resting order that each execution hit, so the exchange's
own matching can be compared with the rebuilt queues (D-021).

| Executions | Count | First at the best | Behind at the best | Below the best |
|---|---:|---:|---:|---:|
| Before market hours | 43,728 | 100% | 0 | 0 |
| Market hours | 7,998,757 | 99.912% | 7,032 | 0 |
| After hours | 54,510 | 99.956% | 24 | 0 |

`OrderBook` and `MapOrderBook`, compared at full depth through the day:
21 checkpoints, 120,364 book comparisons, no difference.
Executions at a stated price, mostly the opening and closing crosses, are
counted apart.

## Across twenty NASDAQ days

Every public TotalView-ITCH 5.0 day that fits on the disk, chosen by rule
before any was run (D-023): 20 days from 2019 to 2026, 11,079,320,637 book
messages. Same method; medians of three runs.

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

`OrderBook` is **3.81× to 5.00×** faster than the `std::map` baseline on every day.

## On several cores

30 January 2019 with the books split across threads by instrument (D-025).
Three rounds, medians. In separate checks with 2, 4 and 8 shards the result
matched the single-threaded replay on every one of the day's 8,695 instruments.

**Books alone**

| Threads | Median (s) | Runs (s) | Speed-up | Busiest shard / mean |
|---:|---:|---|---:|---:|
| 1 | 32.14 | 31.28 · 32.14 · 32.18 | 1.00× | 1.000 |
| 2 | 17.20 | 17.20 · 17.12 · 18.47 | 1.87× | 1.004 |
| 4 | 9.81 | 9.59 · 9.81 · 11.01 | **3.28×** | 1.013 |
| 8 | 6.94 | 6.64 · 7.02 · 6.94 | **4.63×** | 1.083 |

**Whole day**, with reading and decoding:

| Configuration | Median (s) | Runs (s) | Speed-up |
|---|---:|---|---:|
| serial, one thread | 48.83 | 49.79 · 48.77 · 48.83 | 1.00× |
| pipeline, 1 book thread | 32.80 | 34.45 · 32.64 · 32.80 | 1.49× |
| pipeline, 2 book threads | 21.10 | 21.10 · 21.14 · 21.09 | 2.31× |
| pipeline, 4 book threads | 20.81 | 20.78 · 20.97 · 20.81 | **2.35×** |
| pipeline, 8 book threads | 20.74 | 20.62 · 20.74 · 20.96 | 2.35× |

## On Linux x86-64

The same day on GitHub-hosted Linux servers (D-024). Run 1: AMD EPYC 7763,
GCC 13.3. Run 2: Intel Xeon Platinum 8370C, GCC 13.3 and Clang 18.1, with and
without huge pages. Every run applied all 363,118,215 messages consistently.

| Run | Configuration | `OrderBook` | Runs | `MapOrderBook` | Runs | Speed-up |
|---|---|---:|---|---:|---|---:|
| 1 | GCC | 55.22 s | 54.75 · 55.22 · 56.17 | 170.70 s | 170.70 · 168.39 · 171.00 | **3.09×** |
| 2 | GCC | 48.25 s | 49.62 · 48.25 · 48.20 | 162.24 s | 166.32 · 162.24 · 161.67 | **3.36×** |
| 2 | GCC, huge pages | 40.71 s | 41.38 · 40.71 · 39.99 | 130.03 s | 131.72 · 130.03 · 129.54 | **3.19×** |
| 2 | Clang | 54.67 s | 54.75 · 53.89 · 54.67 | 169.19 s | 174.08 · 169.19 · 169.05 | **3.09×** |
| 2 | Clang, huge pages | 44.49 s | 44.49 · 44.50 · 44.42 | 136.88 s | 136.30 · 140.21 · 136.88 | **3.08×** |

Across both servers and both compilers, `OrderBook` is **3.1–3.4×** faster than the baseline.

## Backtest kernel

The C++ kernel (D-015) against the Python reference it reproduces. Both run
the full pipeline for one parameter set: signal, monthly portfolio, daily NAV
and metrics. In-sample panel, 375 trading days × 464 tickers, 96 parameter
sets; Apple M1, single thread, median of 9 interleaved rounds.

**Agreement first.** Before anything is timed, every variant must reproduce
the reference on all 96 sets: 0 differing picks over 664 rebalances and 75,269
positions, NAV within 3.7e-15.

### Where the speed-up comes from: the ablation

Milliseconds per parameter set (D-016):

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

One change at a time:

| Step | From → to | The one change | Faster by |
|---|---|---|---:|
| 1 | pandas rolling → pandas running sums | window method, inside pandas | 1.51× |
| 2 | pandas → numpy, running sums, every day | language | 14.6× |
| 3 | numpy, every day → month-ends | days computed | 3.83× |
| 4 | numpy → C++, running sums, month-ends | language | 3.18× |
| | **Product** | | **270×** |

### Window length

Signal step on a 2,520-day × 500-stock panel. Running sums cost the same at any window length:

| Window (months) | 1 | 2 | 3 | 6 | 9 | 12 | 18 | 24 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| pandas rolling, every day, ms | 98.5 | 98.1 | 97.6 | 96.7 | 96.8 | 99.0 | 97.4 | 94.8 |
| pandas running sums, every day, ms | 66.8 | 66.4 | 67.0 | 65.7 | 64.9 | 64.6 | 64.5 | 64.2 |
| numpy two-pass, ms | 7.0 | 14.2 | 21.9 | 45.4 | 63.0 | 86.0 | 112.9 | 138.7 |
| numpy running sums, ms | 1.48 | 1.58 | 1.59 | 1.57 | 1.50 | 1.43 | 1.47 | 1.38 |
| C++ two-pass, ms | 2.9 | 6.1 | 10.4 | 21.0 | 35.1 | 48.0 | 73.3 | 96.8 |
| C++ running sums, ms | 0.81 | 0.81 | 0.79 | 0.74 | 0.71 | 0.68 | 0.62 | 0.57 |
