# C++ Engine — Benchmark History

Every benchmark run worth keeping is recorded here, so the effect of each
optimization can be compared with earlier versions. Rows are never edited;
newer rows go on top.

## Environment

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
