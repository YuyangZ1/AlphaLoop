# C++ Engine — Development Log

A dated record of what was built, how it was verified, and what comes next.
Newest entries at the top. Design rationale lives in [DECISIONS.md](DECISIONS.md);
performance numbers live in [BENCHMARKS.md](BENCHMARKS.md).

Entry template:

```
## YYYY-MM-DD — <short title>
**Stage:** <1–4>   **Branch:** <branch>   **Commit:** <hash>

### Done
### Verified
### Issues / learnings
### Next
```

---

## 2026-12-05 — Stage-1 reference order book implemented
**Stage:** 1   **Branch:** feat/cpp-orderbook

### Done
- Implemented `OrderBook` (`cpp/src/order_book.cpp`, `order_book.hpp`): price-time priority matching for limit and market orders, partial fills on both sides, trades at the maker's price, and O(1) cancels through an order-id index. Data structures recorded in D-005.
- Zero-quantity orders are now rejected without touching the book (D-006); added `Matching.ZeroQuantityOrderIsIgnored`.

### Verified
- Release build (`-O3`, `-Wall -Wextra -Wpedantic`): no warnings; **20/20 tests pass**.
- Debug build with AddressSanitizer + UBSan (`-DALPHALOOP_SANITIZE=ON`, dir `cpp/build-asan`): **20/20 tests pass**, no sanitizer reports.

### Issues / learnings
- Bid and ask maps have different comparator types, so they cannot share one variable. Writing `match` as a template over the level type, and using the map's own `key_comp()` as the "crosses" test, removes the duplicated buy/sell logic.
- Iterator stability is the core correctness property: the cancel index stores `std::list` iterators, which stay valid only because list erasure never moves other nodes.
- The previous log entry miscounted the test suite; corrected there.

### Next
- Stage 2: randomized differential test against a deliberately simple reference model, run under the sanitizers.
- Stage 3: order-flow generator and baseline benchmark of this implementation, recorded in BENCHMARKS.md before any optimization.

---

## 2026-12-05 — Stage-1 matching spec (tests first)
**Stage:** 1   **Branch:** feat/cpp-orderbook

### Done
- Wrote `cpp/tests/test_matching.cpp`: 17 tests covering resting orders, price and time priority, partial fills on both sides, no trade-through, market orders, and cancels.
- Recorded the matching rules as decision D-004.

### Verified
- Suite builds. Against the empty skeleton: 4/19 pass, 15/19 fail — expected, matching is not implemented yet. (Corrected: an earlier version of this entry miscounted the tests as 18.)

### Next
- Implement `OrderBook` internals until all tests pass.

---

## 2026-12-05 — Project skeleton
**Stage:** 1   **Branch:** feat/cpp-orderbook

### Done
- Created `cpp/` with CMake build (C++17, `-Wall -Wextra -Wpedantic`, optional ASan/UBSan).
- Defined core types in `types.hpp`: integer-tick `Price`, `Quantity`, `OrderId`, `Side`, `OrderType`, `Order`, `Trade`.
- Declared the `OrderBook` public interface: `submit`, `cancel`, `best_bid`, `best_ask`, `volume_at`, `order_count`.
- Added GoogleTest (v1.15.2, fetched at configure time) with two smoke tests on an empty book.

### Verified
- Toolchain: Apple Clang 16, CMake 4.5.1 (installed via Homebrew), Apple M1.
- Clean configure and build; `ctest`: **2/2 tests passed**.

### Issues / learnings
- Homebrew built CMake from source on this macOS version (~10 min); no action needed, but worth knowing for a fresh machine.

### Next
- Implement the stage-1 reference book: price levels per side, FIFO queue per level, id index for cancels.
- Implement matching: limit and market orders, partial fills, trades at the maker's price.
