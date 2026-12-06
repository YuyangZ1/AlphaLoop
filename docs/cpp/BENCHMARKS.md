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
