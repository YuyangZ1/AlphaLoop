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
