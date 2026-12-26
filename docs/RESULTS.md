# Results

Headline figures in full, with how each was measured. For an overview, see the [README](../README.md); for the strategy's robustness checks, [ROBUSTNESS.md](ROBUSTNESS.md).

## Strategy

| Metric | Strategy | Equal-weight benchmark | SPY |
|---|---:|---:|---:|
| Annualized return | **34.3%** | 17.7% | 20.1% |
| Sharpe ratio | **1.82** | 1.40 | 1.46 |
| Transaction costs | 5 bps / side | — | — |

<sub>Out-of-sample, Dec 2025 – Jun 2026 · S&P 500 universe · monthly rebalance · 6-1 risk-adjusted momentum, top 20%, equal weight · SPY with dividends reinvested, the strategy and the equal-weight benchmark without.</sub>

### Factor attribution

| | Out-of-sample | In-sample |
|---|---:|---:|
| Total return, strategy vs SPY | **+14.8%** vs +8.5% | +10.5% vs +11.1% |
| Beta to SPY | 1.05 | 1.06 |
| Momentum loading (t) | **0.38 (10.3)** | 0.30 (4.8) |
| Alpha after FF5 + momentum, a year (t) | −14.2% (−1.2) | +0.4% (0.0) |
| R², FF5 + momentum | 0.83 | 0.79 |

<sub>Daily excess returns over T-bills, 107 and 110 days · Newey-West standard errors, 4 lags · SPY with dividends reinvested, strategy price returns only · factors from the Kenneth R. French Data Library. Neither alpha is distinguishable from zero; the momentum loading is significant in both windows. Method in [ATTRIBUTION.md](ATTRIBUTION.md).</sub>

### Matching engine

| Implementation | Throughput | p99 | p99.9 |
|---|---:|---:|---:|
| `std::map` + `std::list` baseline | 11.5M ops/s | 542 ns | 792 ns |
| **AlphaLoop `OrderBook`** | **47.4M ops/s** | **84 ns** | **125 ns** |

<sub>2M-operation synthetic order flow (limit, market, cancel) at ~2,500 resting orders · single thread, Apple M1, Clang `-O3` · median of 5 runs. Method and per-optimization results in [cpp/BENCHMARKS.md](cpp/BENCHMARKS.md).</sub>

### Twenty NASDAQ days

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

<sub>NASDAQ TotalView-ITCH 5.0: every public day file that fits on the disk, chosen by rule before any was run ([D-023](cpp/DECISIONS.md)) · books alone, with reading and decoding left out · single thread, Apple M1, Clang `-O3` · median of 3 alternating runs per book and day. The price-level window (1,024 levels per side) was sized on 30 January 2019 and kept for every day. Per-day results in [cpp/BENCHMARKS.md](cpp/BENCHMARKS.md#across-twenty-nasdaq-days); the audit in [cpp/DECISIONS.md](cpp/DECISIONS.md) (D-020 to D-023). Executions at a stated price, mostly the opening, closing and halt crosses, are counted apart. The raw feed is not redistributed.</sub>

On Linux x86-64 servers (AMD EPYC and Intel Xeon, GCC and Clang) the day replays to the same results, and the optimized book is **3.1–3.4×** faster ([details](cpp/BENCHMARKS.md#on-linux-x86-64)).

Split across cores by instrument, the books replay the day **3.3× faster on 4 cores** and 4.6× on 8, and every one of its 8,695 instruments ends identical to the single-threaded replay ([details](cpp/BENCHMARKS.md#on-several-cores)).

### Backtest kernel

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

<sub>Full pipeline per set (signal, monthly portfolio, daily NAV, metrics) on the in-sample panel, 375 days × 464 tickers · Apple M1, single thread · median of 9 interleaved rounds. Every variant matches the reference on all 96 sets before it is timed: no differing pick over 664 rebalances, NAV within 1e-14. The full 3-factor table, window-length scaling and a precision study are in [cpp/BENCHMARKS.md](cpp/BENCHMARKS.md#where-the-speed-up-comes-from-the-ablation).</sub>
