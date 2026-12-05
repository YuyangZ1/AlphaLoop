#pragma once

#include <cstddef>
#include <functional>
#include <list>
#include <map>
#include <optional>
#include <unordered_map>
#include <vector>

#include "alphaloop/types.hpp"

namespace alphaloop {

// Limit order book with price-time priority.
//
// Stage 1 (reference implementation): correctness first, using standard
// containers. Later stages replace the internals for performance while
// keeping this public interface unchanged.
class OrderBook {
 public:
  // Match an incoming order against the opposite side, then rest any
  // remaining limit quantity on the book. Returns the trades produced,
  // in execution order.
  std::vector<Trade> submit(const Order& order);

  // Remove a resting order. Returns false if the id is not on the book.
  bool cancel(OrderId id);

  std::optional<Price> best_bid() const;
  std::optional<Price> best_ask() const;

  // Total resting quantity at one price level on one side.
  Quantity volume_at(Side side, Price price) const;

  // Number of orders currently resting on the book.
  std::size_t order_count() const;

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
  void rest(Levels& own, const Order& order, Quantity remaining);

  template <class Levels>
  void remove(Levels& levels, const Locator& loc);

  BidLevels bids_;
  AskLevels asks_;
  std::unordered_map<OrderId, Locator> index_;
};

}  // namespace alphaloop
