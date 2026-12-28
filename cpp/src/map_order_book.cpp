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
void MapOrderBook::rest(Levels& own, OrderId id, Side side, Price price, Quantity remaining) {
  Level& level = own[price];
  level.orders.push_back(RestingOrder{id, remaining});
  level.total += remaining;
  index_[id] = Locator{side, price, std::prev(level.orders.end())};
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
      rest(bids_, order.id, order.side, order.price, remaining);
    } else {
      rest(asks_, order.id, order.side, order.price, remaining);
    }
  }
  return trades;
}

void MapOrderBook::remove(const Locator& loc) {
  if (loc.side == Side::Buy) {
    remove(bids_, loc);
  } else {
    remove(asks_, loc);
  }
}

bool MapOrderBook::add(OrderId id, Side side, Price price, Quantity quantity) {
  if (quantity == 0 || index_.count(id) != 0) return false;
  if (side == Side::Buy) {
    rest(bids_, id, side, price, quantity);
  } else {
    rest(asks_, id, side, price, quantity);
  }
  return true;
}

Quantity MapOrderBook::reduce(OrderId id, Quantity quantity) {
  auto it = index_.find(id);
  if (it == index_.end()) return 0;
  const Locator loc = it->second;
  const Quantity taken = std::min(quantity, loc.it->remaining);
  if (taken == loc.it->remaining) {
    index_.erase(it);
    remove(loc);
  } else {
    loc.it->remaining -= taken;
    if (loc.side == Side::Buy) {
      bids_.find(loc.price)->second.total -= taken;
    } else {
      asks_.find(loc.price)->second.total -= taken;
    }
  }
  return taken;
}

bool MapOrderBook::cancel(OrderId id) {
  auto it = index_.find(id);
  if (it == index_.end()) {
    return false;
  }
  const Locator loc = it->second;
  index_.erase(it);
  remove(loc);
  return true;
}

bool MapOrderBook::replace(OrderId old_id, OrderId new_id, Price price, Quantity quantity) {
  auto it = index_.find(old_id);
  if (it == index_.end() || quantity == 0) return false;
  if (new_id != old_id && index_.count(new_id) != 0) return false;
  const Locator loc = it->second;
  index_.erase(it);
  remove(loc);
  if (loc.side == Side::Buy) {
    rest(bids_, new_id, loc.side, price, quantity);
  } else {
    rest(asks_, new_id, loc.side, price, quantity);
  }
  return true;
}

template <class Levels>
void MapOrderBook::collect(const Levels& levels, std::size_t max_levels,
                           std::vector<std::pair<Price, Quantity>>& out) {
  for (auto it = levels.begin(); it != levels.end() && out.size() < max_levels; ++it) {
    out.emplace_back(it->first, it->second.total);
  }
}

std::vector<std::pair<Price, Quantity>> MapOrderBook::depth(Side side, std::size_t max_levels) const {
  std::vector<std::pair<Price, Quantity>> out;
  if (side == Side::Buy) {
    collect(bids_, max_levels, out);
  } else {
    collect(asks_, max_levels, out);
  }
  return out;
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

bool MapOrderBook::contains(OrderId id) const { return index_.count(id) != 0; }

bool MapOrderBook::rename(OrderId old_id, OrderId new_id) {
  const auto found = index_.find(old_id);
  if (found == index_.end() || index_.count(new_id) != 0) return false;
  const Locator loc = found->second;
  index_.erase(found);
  loc.it->id = new_id;
  index_.emplace(new_id, loc);
  return true;
}

std::optional<OrderId> MapOrderBook::front(Side side) const {
  if (side == Side::Buy) {
    if (bids_.empty()) return std::nullopt;
    return bids_.begin()->second.orders.front().id;
  }
  if (asks_.empty()) return std::nullopt;
  return asks_.begin()->second.orders.front().id;
}

std::optional<OrderInfo> MapOrderBook::order_info(OrderId id) const {
  const auto found = index_.find(id);
  if (found == index_.end()) return std::nullopt;
  const Locator& loc = found->second;
  const Queue& queue = loc.side == Side::Buy ? bids_.at(loc.price).orders : asks_.at(loc.price).orders;
  const auto ahead = static_cast<std::size_t>(std::distance(queue.begin(), Queue::const_iterator(loc.it)));
  return OrderInfo{loc.side, loc.price, loc.it->remaining, ahead};
}

bool MapOrderBook::orders_ahead(OrderId id, std::vector<std::pair<OrderId, Quantity>>& out) const {
  out.clear();
  const auto found = index_.find(id);
  if (found == index_.end()) return false;
  const Locator& loc = found->second;
  const Queue& queue = loc.side == Side::Buy ? bids_.at(loc.price).orders : asks_.at(loc.price).orders;
  for (auto it = queue.begin(); it != Queue::const_iterator(loc.it); ++it) out.emplace_back(it->id, it->remaining);
  return true;
}

}  // namespace alphaloop
