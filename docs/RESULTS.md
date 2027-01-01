# Results

AlphaLoop's measured performance, and how each figure was obtained. For an overview, see the [README](../README.md).

## Matching engine

| Implementation | Throughput | p99 | p99.9 |
|---|---:|---:|---:|
| `std::map` + `std::list` baseline | 11.5M ops/s | 542 ns | 792 ns |
| **AlphaLoop `OrderBook`** | **47.4M ops/s** | **84 ns** | **125 ns** |

<sub>2M-operation synthetic order flow (limit, market, cancel) at ~2,500 resting orders · single thread, Apple M1, Clang `-O3` · median of 5 runs. Each optimization step is in [cpp/BENCHMARKS.md](cpp/BENCHMARKS.md).</sub>

## Twenty NASDAQ days

| Check on the rebuilt books | Result |
|---|---:|
| Trading days replayed | 20, from 2019 to 2026 |
| Book messages applied (add, execute, cancel, delete, replace) | 11,079,320,637 of 11,079,320,637 |
| Optimized book vs baseline, full depth every hour | 0 differences in 3,300,266 comparisons |
| Executions in market hours that hit the first order at the best price | **99.60–99.93%** by day |
| Speed of the optimized book over the `std::map` baseline | **3.81–5.00×** by day |

One day in detail, 30 January 2019:

| Book | Time for the day | Messages/s | Add p99.9 |
|---|---:|---:|---:|
| `std::map` baseline | 142.9 s | 2.54M | 1,459 ns |
| **AlphaLoop `OrderBook`** | **31.2 s** | **11.65M** | **750 ns** |

<sub>NASDAQ TotalView-ITCH 5.0: every public day file that fits on the disk, chosen by rule before any was run ([D-023](DESIGN.md#real-exchange-data)) · books alone, with reading and decoding left out · single thread, Apple M1, Clang `-O3` · median of 3 alternating runs per book and day. Per-day results in [cpp/BENCHMARKS.md](cpp/BENCHMARKS.md#across-twenty-nasdaq-days). Executions at a stated price, mostly the opening, closing and halt crosses, are counted apart. The raw feed is not redistributed.</sub>

On Linux x86-64 servers (AMD EPYC and Intel Xeon, GCC and Clang) the day replays to the same results, and the optimized book is **3.1–3.4×** faster ([details](cpp/BENCHMARKS.md#on-linux-x86-64)).

Split across cores by instrument, the books replay the day **3.3× faster on 4 cores** and 4.6× on 8, and every one of its 8,695 instruments ends identical to the single-threaded replay ([details](cpp/BENCHMARKS.md#on-several-cores)).

## Strategy research

| Check | Result |
|---|---:|
| Momentum loading, 303 trading days | **0.32** (t = 10.0) |
| Periods with a significant momentum loading | 3 of 3 (t = 4.8, 10.3, 4.0) |
| Daily return variation explained by the six factors | 76% |
| Month-end portfolios where the live code matches the backtest, name for name | **6 of 6** |
| Orders filled in the first live paper rebalance | **269 of 269** |

<sub>Fama-French five factors plus momentum, Newey-West standard errors. The loading measures what the portfolio holds, not how much it returns. Factors from the Kenneth R. French Data Library.</sub>

## Backtest kernel

| Implementation | Per parameter set | 96-set sweep |
|---|---:|---:|
| pandas reference | 57 ms | 5.5 s |
| vectorised numpy, same algorithm as the kernel | 0.67 ms | 64 ms |
| **AlphaLoop C++ kernel** | **0.21 ms** | **20 ms** |

| Step (one change at a time) | Faster by |
|---|---:|
| Running-sum windows, still in pandas | 1.5× |
| pandas → vectorised numpy, same algorithm | 14.6× |
| Signals on rebalance days only | 3.8× |
| numpy → C++, same algorithm | 3.2× |
| **Total** | **270×** |

<sub>Full pipeline per set (signal, monthly portfolio, daily NAV, metrics) on the in-sample panel, 375 days × 464 tickers · Apple M1, single thread · median of 9 interleaved rounds. Every variant matches the reference on all 96 sets before it is timed: no differing pick over 664 rebalances, NAV within 1e-14. Every variant and the window-length scaling are in [cpp/BENCHMARKS.md](cpp/BENCHMARKS.md#where-the-speed-up-comes-from-the-ablation).</sub>
