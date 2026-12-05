#pragma once

#include <cstddef>
#include <cstdint>
#include <optional>
#include <vector>

#include "alphaloop/detail/flat_id_map.hpp"
#include "alphaloop/types.hpp"

namespace alphaloop {

// Limit order book with price-time priority, optimized for low allocation.
//
// Same public interface and behaviour as MapOrderBook (the stage-1 baseline);
// both pass the same test suites. Optimizations are recorded one by one in
// docs/cpp/BENCHMARKS.md and docs/cpp/DECISIONS.md.
//
// Limitation: price levels are stored in a tick-indexed array per side, so the
// prices resting on one side must fit in a window of at most kMaxWindowTicks
// ticks (exchanges enforce price bands, so real books satisfy this).
// submit() throws std::length_error if a price would exceed that window.
class OrderBook {
 public:
  static constexpr std::size_t kMaxWindowTicks = std::size_t{1} << 22;  // ~4.2M levels

  // Match an incoming order against the opposite side, then rest any
  // remaining limit quantity on the book. Returns the trades produced,
  // in execution order.
  std::vector<Trade> submit(const Order& order);

  // Same as above, but writes the trades into `trades` (cleared first). A
  // caller that reuses one buffer avoids a heap allocation per trading order.
  void submit(const Order& order, std::vector<Trade>& trades);

  // Remove a resting order. Returns false if the id is not on the book.
  bool cancel(OrderId id);

  std::optional<Price> best_bid() const;
  std::optional<Price> best_ask() const;

  // Total resting quantity at one price level on one side.
  Quantity volume_at(Side side, Price price) const;

  // Number of orders currently resting on the book.
  std::size_t order_count() const;

 private:
  using NodeIndex = std::uint32_t;
  static constexpr NodeIndex kNil = UINT32_MAX;

  // A resting order. Nodes live in one pooled vector and are linked into
  // their price level's FIFO queue by index, so resting and filling an order
  // does not allocate once the pool has grown to the book's working size.
  struct Node {
    OrderId id;
    Quantity remaining;
    Price price;
    NodeIndex prev;
    NodeIndex next;
    Side side;
  };

  struct Level {
    NodeIndex head = kNil;  // oldest order (matched first)
    NodeIndex tail = kNil;  // newest order
    Quantity total = 0;     // sum of `remaining` over the queue
  };

  // One side of the book: a contiguous array of levels indexed by
  // (price - base), plus the best price and the number of non-empty levels.
  struct BookSide {
    explicit BookSide(bool bid) : is_bid(bid) {}

    bool is_bid;
    Price base = 0;
    std::vector<Level> levels;
    std::size_t nonempty = 0;  // levels with at least one order
    Price best = 0;            // valid only when nonempty > 0

    // True if price a is better than price b for this side.
    bool better(Price a, Price b) const { return is_bid ? a > b : a < b; }
    bool contains(Price p) const {
      return !levels.empty() && p >= base && p < base + static_cast<Price>(levels.size());
    }
    Level& at(Price p) { return levels[static_cast<std::size_t>(p - base)]; }
    const Level& at(Price p) const { return levels[static_cast<std::size_t>(p - base)]; }

    void ensure(Price p);           // grow the window to include p
    void level_added(Price p);      // a level just became non-empty
    void level_removed(Price p);    // a level just became empty
  };

  Quantity match(BookSide& opposite, const Order& order, std::vector<Trade>& trades);
  void rest(BookSide& own, const Order& order, Quantity remaining);
  void unlink(BookSide& side, NodeIndex n);

  BookSide& side_of(Side s) { return s == Side::Buy ? bids_ : asks_; }

  NodeIndex allocate_node();
  void free_node(NodeIndex n);

  BookSide bids_{true};
  BookSide asks_{false};
  std::vector<Node> nodes_;
  std::vector<NodeIndex> free_nodes_;
  detail::FlatIdMap index_;  // order id -> node
};

}  // namespace alphaloop
