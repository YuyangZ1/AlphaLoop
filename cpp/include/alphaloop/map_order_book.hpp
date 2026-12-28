#pragma once

#include <cstddef>
#include <functional>
#include <list>
#include <map>
#include <optional>
#include <unordered_map>
#include <utility>
#include <vector>

#include "alphaloop/types.hpp"

namespace alphaloop {

// Baseline limit order book with price-time priority (stage-1 design).
//
// Kept unchanged as the performance baseline for benchmarks and as a second
// implementation under test. See docs/cpp/DECISIONS.md D-005 and D-008.
class MapOrderBook {
 public:
  // Match an incoming order against the opposite side, then rest any
  // remaining limit quantity on the book. Returns the trades produced,
  // in execution order.
  std::vector<Trade> submit(const Order& order);

  // Feed events, without matching; same contract as OrderBook's.
  bool add(OrderId id, Side side, Price price, Quantity quantity);
  Quantity reduce(OrderId id, Quantity quantity);

  // Remove a resting order. Returns false if the id is not on the book.
  bool cancel(OrderId id);

  bool replace(OrderId old_id, OrderId new_id, Price price, Quantity quantity);

  std::optional<Price> best_bid() const;
  std::optional<Price> best_ask() const;

  // Total resting quantity at one price level on one side.
  Quantity volume_at(Side side, Price price) const;

  // Up to `max_levels` non-empty levels of one side, best first.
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

 private:
  struct RestingOrder {
    OrderId id;
    Quantity remaining;
  };

  // Orders at one price, in arrival order. std::list keeps iterators to
  // other orders valid when one is erased, which the cancel index relies on.
  using Queue = std::list<RestingOrder>;

  struct Level {
    Queue orders;
    Quantity total = 0;  // sum of `remaining` over `orders`
  };

  // Both sides are sorted best-first, so begin() is always the best price.
  using BidLevels = std::map<Price, Level, std::greater<Price>>;
  using AskLevels = std::map<Price, Level, std::less<Price>>;

  // Where a resting order lives, for O(1) access on cancel.
  struct Locator {
    Side side;
    Price price;
    Queue::iterator it;
  };

  template <class Levels>
  Quantity match(Levels& opposite, const Order& order, std::vector<Trade>& trades);

  template <class Levels>
  void rest(Levels& own, OrderId id, Side side, Price price, Quantity remaining);

  template <class Levels>
  void remove(Levels& levels, const Locator& loc);
  void remove(const Locator& loc);

  template <class Levels>
  static void collect(const Levels& levels, std::size_t max_levels,
                      std::vector<std::pair<Price, Quantity>>& out);

  BidLevels bids_;
  AskLevels asks_;
  std::unordered_map<OrderId, Locator> index_;
};

}  // namespace alphaloop
