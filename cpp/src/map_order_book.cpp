#include "alphaloop/map_order_book.hpp"

#include <algorithm>
#include <iterator>

namespace alphaloop {

// ---- Matching ---------------------------------------------------------------

// Fill `order` against the opposite side, best price first and FIFO within a
// price level. Returns the quantity left unfilled.
//
// `Levels` is either BidLevels or AskLevels. Both are sorted best-first, and
// their comparator expresses "better than": for asks `a < b`, for bids `a > b`.
// A limit order can trade at level price `p` unless its own limit is strictly
// better than `p` from the book's point of view, i.e. unless comp(limit, p).
template <class Levels>
Quantity MapOrderBook::match(Levels& opposite, const Order& order,
                          std::vector<Trade>& trades) {
  Quantity remaining = order.quantity;
  const auto better = opposite.key_comp();

  while (remaining > 0 && !opposite.empty()) {
    auto level_it = opposite.begin();
    const Price price = level_it->first;
    if (order.type == OrderType::Limit && better(order.price, price)) {
      break;  // best opposite price is beyond our limit
    }

    Level& level = level_it->second;
    while (remaining > 0 && !level.orders.empty()) {
      RestingOrder& maker = level.orders.front();
      const Quantity fill = std::min(remaining, maker.remaining);

      trades.push_back(Trade{maker.id, order.id, price, fill});
      remaining -= fill;
      maker.remaining -= fill;
      level.total -= fill;

      if (maker.remaining == 0) {
        index_.erase(maker.id);
        level.orders.pop_front();
      }
    }

    if (level.orders.empty()) {
      opposite.erase(level_it);
    }
  }
  return remaining;
}

template <class Levels>
void MapOrderBook::rest(Levels& own, const Order& order, Quantity remaining) {
  Level& level = own[order.price];
  level.orders.push_back(RestingOrder{order.id, remaining});
  level.total += remaining;
  index_[order.id] = Locator{order.side, order.price, std::prev(level.orders.end())};
}

template <class Levels>
void MapOrderBook::remove(Levels& levels, const Locator& loc) {
  auto level_it = levels.find(loc.price);
  Level& level = level_it->second;
  level.total -= loc.it->remaining;
  level.orders.erase(loc.it);
  if (level.orders.empty()) {
    levels.erase(level_it);
  }
}

// ---- Public interface -------------------------------------------------------

std::vector<Trade> MapOrderBook::submit(const Order& order) {
  std::vector<Trade> trades;
  if (order.quantity == 0) {
    return trades;  // nothing to do; never rest an empty order
  }

  Quantity remaining = order.side == Side::Buy ? match(asks_, order, trades)
                                               : match(bids_, order, trades);

  if (order.type == OrderType::Limit && remaining > 0) {
    if (order.side == Side::Buy) {
      rest(bids_, order, remaining);
    } else {
      rest(asks_, order, remaining);
    }
  }
  return trades;
}

bool MapOrderBook::cancel(OrderId id) {
  auto it = index_.find(id);
  if (it == index_.end()) {
    return false;
  }
  const Locator loc = it->second;
  index_.erase(it);
  if (loc.side == Side::Buy) {
    remove(bids_, loc);
  } else {
    remove(asks_, loc);
  }
  return true;
}

std::optional<Price> MapOrderBook::best_bid() const {
  if (bids_.empty()) return std::nullopt;
  return bids_.begin()->first;
}

std::optional<Price> MapOrderBook::best_ask() const {
  if (asks_.empty()) return std::nullopt;
  return asks_.begin()->first;
}

Quantity MapOrderBook::volume_at(Side side, Price price) const {
  if (side == Side::Buy) {
    auto it = bids_.find(price);
    return it == bids_.end() ? 0 : it->second.total;
  }
  auto it = asks_.find(price);
  return it == asks_.end() ? 0 : it->second.total;
}

std::size_t MapOrderBook::order_count() const { return index_.size(); }

}  // namespace alphaloop
