#pragma once

#include <cstddef>
#include <cstdint>
#include <iterator>
#include <map>
#include <optional>
#include <utility>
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
// Price levels (D-019). Each side keeps a fixed-size window of levels, indexed
// by price, around its best price, with a bitmap of the non-empty ones; levels
// outside the window live in a sorted map. The best price is always inside the
// window, so matching, adding near the touch and cancelling there touch only
// the array. A price far from the market (an exchange's stub quote, say) costs
// one map insert. When the best price leaves the window, the window is moved to
// it: levels that fall outside go to the map, map levels that fall inside come
// back. Any int64 price can rest; there is no price-range limit.
//
// Two ways to change the book:
//   - submit() matches an incoming order and rests the remainder, as an
//     exchange's matching engine does;
//   - add(), reduce(), cancel() and replace() apply events as an exchange's
//     order-by-order feed reports them (NASDAQ ITCH: add, execute or partial
//     cancel, delete, replace), without matching.
class OrderBook {
 public:
  // 1,024 levels: as fast as larger windows on a real day, with less memory
  // and a shorter tail (D-022).
  static constexpr std::size_t kDefaultWindowLevels = 1'024;

  // `window_levels`: levels per side kept in the array; a power of two, at
  // least 64. Throws std::invalid_argument otherwise.
  explicit OrderBook(std::size_t window_levels = kDefaultWindowLevels);

  // Match an incoming order against the opposite side, then rest any
  // remaining limit quantity on the book. Returns the trades produced,
  // in execution order.
  std::vector<Trade> submit(const Order& order);

  // Same as above, but writes the trades into `trades` (cleared first). A
  // caller that reuses one buffer avoids a heap allocation per trading order.
  void submit(const Order& order, std::vector<Trade>& trades);

  // Rest a limit order without matching, at the back of its price level.
  // Returns false, and changes nothing, if `quantity` is 0 or `id` is already
  // on the book. The book may be left crossed; that is the caller's view of
  // the exchange, not an error.
  bool add(OrderId id, Side side, Price price, Quantity quantity);

  // Take up to `quantity` off a resting order, keeping its place in the queue;
  // the order is removed when nothing is left. Returns the quantity taken off:
  // less than asked if the order had less, 0 if `id` is not on the book.
  Quantity reduce(OrderId id, Quantity quantity);

  // Remove a resting order. Returns false if the id is not on the book.
  bool cancel(OrderId id);

  // Remove `old_id` and rest `new_id` on the same side at `price` with
  // `quantity`, at the back of its level: a replaced order loses its time
  // priority. Returns false, and changes nothing, if `old_id` is not on the
  // book, `quantity` is 0, or `new_id` is already on the book (other than as
  // `old_id`).
  bool replace(OrderId old_id, OrderId new_id, Price price, Quantity quantity);

  std::optional<Price> best_bid() const;
  std::optional<Price> best_ask() const;

  // Total resting quantity at one price level on one side.
  Quantity volume_at(Side side, Price price) const;

  // Up to `max_levels` non-empty levels of one side, best first, as
  // (price, total quantity).
  std::vector<std::pair<Price, Quantity>> depth(Side side, std::size_t max_levels) const;

  // Number of orders currently resting on the book.
  std::size_t order_count() const;
  // True if an order with this id is resting.
  bool contains(OrderId id) const;
  // Give a resting order a new id, keeping its place in the queue. False if
  // old_id is not resting or new_id is.
  bool rename(OrderId old_id, OrderId new_id);
  // Side, price, shares left and place in the queue of a resting order;
  // walks its queue from the front, so it costs the orders ahead of it.
  std::optional<OrderInfo> order_info(OrderId id) const;
  // The orders ahead of a resting order in its level's queue, front first, as
  // (id, shares left), written into `out` (cleared first). False, and `out`
  // left empty, if `id` is not resting. Walks the queue like order_info.
  bool orders_ahead(OrderId id, std::vector<std::pair<OrderId, Quantity>>& out) const;
  // The order next to trade on one side: first in the queue at the best price.
  std::optional<OrderId> front(Side side) const;

  // ---- Storage statistics -----------------------------------------------------
  std::size_t window_levels() const { return window_levels_; }
  // Non-empty levels of one side held outside the window.
  std::size_t far_levels(Side side) const;
  // Times a side's window has been moved to a new best price.
  std::uint64_t recenters() const { return recenters_; }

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

  // One side of the book: a window of levels indexed by (price - base), a
  // bitmap of its non-empty levels, and a sorted map of the non-empty levels
  // outside it. Invariant: when the side has orders, `best` is inside the
  // window, and every map level is worse than every window level.
  struct BookSide {
    explicit BookSide(bool bid) : is_bid(bid) {}

    bool is_bid;
    Price base = 0;                    // price of levels[0]
    std::vector<Level> levels;         // the window; allocated on first use
    std::vector<std::uint64_t> bits;   // bit i set: levels[i] is non-empty
    std::map<Price, Level> far;        // non-empty levels outside the window
    std::size_t window_nonempty = 0;   // set bits
    Price best = 0;                    // valid only when has_orders()

    bool has_orders() const { return window_nonempty > 0 || !far.empty(); }
    // True if price a is better than price b for this side.
    bool better(Price a, Price b) const { return is_bid ? a > b : a < b; }
    bool in_window(Price p) const {
      return !levels.empty() && p >= base && p - base < static_cast<Price>(levels.size());
    }
    std::size_t slot(Price p) const { return static_cast<std::size_t>(p - base); }
    void set_bit(std::size_t i) { bits[i >> 6] |= std::uint64_t{1} << (i & 63); }
    void clear_bit(std::size_t i) { bits[i >> 6] &= ~(std::uint64_t{1} << (i & 63)); }
    // Nearest non-empty slot strictly worse than slot i (higher for asks,
    // lower for bids), or -1.
    std::ptrdiff_t next_worse(std::size_t i) const;
    // The best level of the map: the highest for bids, the lowest for asks.
    std::map<Price, Level>::iterator far_best() {
      return is_bid ? std::prev(far.end()) : far.begin();
    }
    Level& level(Price p) { return in_window(p) ? levels[slot(p)] : far.find(p)->second; }
  };

  Quantity match(BookSide& opposite, const Order& order, std::vector<Trade>& trades);
  void rest(BookSide& own, OrderId id, Side side, Price price, Quantity quantity);
  void unlink(BookSide& side, NodeIndex n);
  void remove_order(NodeIndex n);
  // A level just became empty: drop it and find the side's next best price.
  void level_removed(BookSide& side, Price price);
  // Move the window so that `price` sits in its middle.
  void recenter(BookSide& side, Price price);

  BookSide& side_of(Side s) { return s == Side::Buy ? bids_ : asks_; }
  const BookSide& side_of(Side s) const { return s == Side::Buy ? bids_ : asks_; }

  NodeIndex allocate_node();
  void free_node(NodeIndex n);

  std::size_t window_levels_;
  BookSide bids_{true};
  BookSide asks_{false};
  std::vector<Node> nodes_;
  std::vector<NodeIndex> free_nodes_;
  detail::FlatIdMap index_;  // order id -> node
  std::vector<std::pair<Price, Level>> moving_;  // scratch for recenter()
  std::uint64_t recenters_ = 0;
};

}  // namespace alphaloop
