#include "alphaloop/order_book.hpp"

#include <algorithm>
#include <stdexcept>

namespace alphaloop {

OrderBook::OrderBook(std::size_t window_levels) : window_levels_(window_levels) {
  if (window_levels < 64 || (window_levels & (window_levels - 1)) != 0) {
    throw std::invalid_argument("OrderBook: window_levels must be a power of two, at least 64");
  }
}

// ---- Price levels: window, bitmap and map (D-019) ------------------------------

std::ptrdiff_t OrderBook::BookSide::next_worse(std::size_t i) const {
  if (is_bid) {
    // Highest set bit below i.
    if (i == 0) return -1;
    std::size_t w = (i - 1) >> 6;
    std::uint64_t word = bits[w] & (~std::uint64_t{0} >> (63 - ((i - 1) & 63)));
    for (;;) {
      if (word != 0) return static_cast<std::ptrdiff_t>((w << 6) + 63 - __builtin_clzll(word));
      if (w == 0) return -1;
      word = bits[--w];
    }
  }
  // Lowest set bit above i.
  const std::size_t j = i + 1;
  if (j >= levels.size()) return -1;
  std::size_t w = j >> 6;
  std::uint64_t word = bits[w] & (~std::uint64_t{0} << (j & 63));
  for (;;) {
    if (word != 0) return static_cast<std::ptrdiff_t>((w << 6) + __builtin_ctzll(word));
    if (++w == bits.size()) return -1;
    word = bits[w];
  }
}

void OrderBook::recenter(BookSide& s, Price price) {
  ++recenters_;
  const Price new_base = price - static_cast<Price>(window_levels_ / 2);
  if (s.levels.empty()) {
    s.levels.assign(window_levels_, Level{});
    s.bits.assign(window_levels_ / 64, 0);
  } else {
    // Take the window's non-empty levels out; only they need moving.
    moving_.clear();
    for (std::size_t w = 0; w < s.bits.size(); ++w) {
      for (std::uint64_t word = s.bits[w]; word != 0; word &= word - 1) {
        const std::size_t i = (w << 6) + static_cast<std::size_t>(__builtin_ctzll(word));
        moving_.emplace_back(s.base + static_cast<Price>(i), s.levels[i]);
        s.levels[i] = Level{};
      }
      s.bits[w] = 0;
    }
    s.window_nonempty = 0;
  }
  s.base = new_base;
  for (const auto& [p, lvl] : moving_) {
    if (s.in_window(p)) {
      s.levels[s.slot(p)] = lvl;
      s.set_bit(s.slot(p));
      ++s.window_nonempty;
    } else {
      s.far.emplace(p, lvl);
    }
  }
  moving_.clear();
  // Map levels the window now covers come back into it.
  const Price end = s.base + static_cast<Price>(s.levels.size());
  for (auto it = s.far.lower_bound(s.base); it != s.far.end() && it->first < end;) {
    s.levels[s.slot(it->first)] = it->second;
    s.set_bit(s.slot(it->first));
    ++s.window_nonempty;
    it = s.far.erase(it);
  }
}

void OrderBook::level_removed(BookSide& s, Price price) {
  if (s.in_window(price)) {
    s.clear_bit(s.slot(price));
    --s.window_nonempty;
  } else {
    s.far.erase(price);
  }
  if (!s.has_orders() || price != s.best) return;
  // The best level emptied. Every other level is worse: the next one in the
  // window, or else the best of the map, to which the window then moves.
  const std::ptrdiff_t next = s.next_worse(s.slot(price));
  if (next >= 0) {
    s.best = s.base + static_cast<Price>(next);
    return;
  }
  s.best = s.far_best()->first;
  recenter(s, s.best);
}

// ---- Node pool --------------------------------------------------------------

OrderBook::NodeIndex OrderBook::allocate_node() {
  if (!free_nodes_.empty()) {
    const NodeIndex n = free_nodes_.back();
    free_nodes_.pop_back();
    return n;
  }
  nodes_.emplace_back();
  return static_cast<NodeIndex>(nodes_.size() - 1);
}

void OrderBook::free_node(NodeIndex n) { free_nodes_.push_back(n); }

// ---- Matching ---------------------------------------------------------------

// Fill `order` against the opposite side, best price first and FIFO within a
// price level. Returns the quantity left unfilled.
Quantity OrderBook::match(BookSide& opposite, const Order& order, std::vector<Trade>& trades) {
  Quantity remaining = order.quantity;

  while (remaining > 0 && opposite.has_orders()) {
    const Price price = opposite.best;
    // The book side's own ordering decides crossing: a limit strictly better
    // than the best opposite price (from that side's view) cannot trade.
    if (order.type == OrderType::Limit && opposite.better(order.price, price)) {
      break;
    }

    Level& level = opposite.levels[opposite.slot(price)];  // the best is in the window
    while (remaining > 0 && level.head != kNil) {
      const NodeIndex n = level.head;
      Node& maker = nodes_[n];
      const Quantity fill = std::min(remaining, maker.remaining);

      trades.push_back(Trade{maker.id, order.id, price, fill});
      remaining -= fill;
      maker.remaining -= fill;
      level.total -= fill;

      if (maker.remaining == 0) {
        index_.erase(maker.id);
        level.head = maker.next;
        if (level.head != kNil) {
          nodes_[level.head].prev = kNil;
        } else {
          level.tail = kNil;
        }
        free_node(n);
      }
    }

    if (level.head == kNil) {
      level_removed(opposite, price);
    }
  }
  return remaining;
}

void OrderBook::rest(BookSide& own, OrderId id, Side side, Price price, Quantity quantity) {
  const bool new_best = !own.has_orders() || own.better(price, own.best);
  if (new_best && !own.in_window(price)) recenter(own, price);

  Level* level;
  if (own.in_window(price)) {
    level = &own.levels[own.slot(price)];
    if (level->head == kNil) {
      own.set_bit(own.slot(price));
      ++own.window_nonempty;
    }
  } else {
    level = &own.far[price];  // worse than the best, outside the window
  }
  if (new_best) own.best = price;

  const NodeIndex n = allocate_node();
  nodes_[n] = Node{id, quantity, price, level->tail, kNil, side};
  if (level->tail != kNil) {
    nodes_[level->tail].next = n;
  } else {
    level->head = n;
  }
  level->tail = n;
  level->total += quantity;
  index_.insert(id, n);
}

void OrderBook::unlink(BookSide& side, NodeIndex n) {
  const Node& node = nodes_[n];
  Level& level = side.level(node.price);
  level.total -= node.remaining;

  if (node.prev != kNil) nodes_[node.prev].next = node.next; else level.head = node.next;
  if (node.next != kNil) nodes_[node.next].prev = node.prev; else level.tail = node.prev;

  const Price price = node.price;
  const bool emptied = level.head == kNil;
  free_node(n);
  if (emptied) level_removed(side, price);
}

void OrderBook::remove_order(NodeIndex n) {
  index_.erase(nodes_[n].id);
  unlink(side_of(nodes_[n].side), n);
}

// ---- Public interface -------------------------------------------------------

std::vector<Trade> OrderBook::submit(const Order& order) {
  std::vector<Trade> trades;
  submit(order, trades);
  return trades;
}

void OrderBook::submit(const Order& order, std::vector<Trade>& trades) {
  trades.clear();
  if (order.quantity == 0) {
    return;  // nothing to do; never rest an empty order
  }

  Quantity remaining = order.side == Side::Buy ? match(asks_, order, trades)
                                               : match(bids_, order, trades);

  if (order.type == OrderType::Limit && remaining > 0) {
    rest(side_of(order.side), order.id, order.side, order.price, remaining);
  }
}

bool OrderBook::add(OrderId id, Side side, Price price, Quantity quantity) {
  if (quantity == 0 || index_.find(id) != nullptr) return false;
  rest(side_of(side), id, side, price, quantity);
  return true;
}

Quantity OrderBook::reduce(OrderId id, Quantity quantity) {
  const NodeIndex* found = index_.find(id);
  if (found == nullptr) return 0;
  const NodeIndex n = *found;
  Node& node = nodes_[n];
  const Quantity taken = std::min(quantity, node.remaining);
  if (taken == node.remaining) {
    remove_order(n);
  } else {
    node.remaining -= taken;
    side_of(node.side).level(node.price).total -= taken;
  }
  return taken;
}

bool OrderBook::cancel(OrderId id) {
  const NodeIndex* found = index_.find(id);
  if (found == nullptr) {
    return false;
  }
  remove_order(*found);
  return true;
}

bool OrderBook::replace(OrderId old_id, OrderId new_id, Price price, Quantity quantity) {
  const NodeIndex* found = index_.find(old_id);
  if (found == nullptr || quantity == 0) return false;
  if (new_id != old_id && index_.find(new_id) != nullptr) return false;
  const Side side = nodes_[*found].side;
  remove_order(*found);
  rest(side_of(side), new_id, side, price, quantity);
  return true;
}

std::optional<Price> OrderBook::best_bid() const {
  if (!bids_.has_orders()) return std::nullopt;
  return bids_.best;
}

std::optional<Price> OrderBook::best_ask() const {
  if (!asks_.has_orders()) return std::nullopt;
  return asks_.best;
}

Quantity OrderBook::volume_at(Side side, Price price) const {
  const BookSide& s = side_of(side);
  if (s.in_window(price)) return s.levels[s.slot(price)].total;
  const auto it = s.far.find(price);
  return it == s.far.end() ? 0 : it->second.total;
}

std::vector<std::pair<Price, Quantity>> OrderBook::depth(Side side, std::size_t max_levels) const {
  std::vector<std::pair<Price, Quantity>> out;
  const BookSide& s = side_of(side);
  if (!s.has_orders() || max_levels == 0) return out;
  // Window levels from the best outwards, then the map, best first.
  std::ptrdiff_t i = static_cast<std::ptrdiff_t>(s.slot(s.best));
  while (i >= 0 && out.size() < max_levels) {
    out.emplace_back(s.base + i, s.levels[static_cast<std::size_t>(i)].total);
    i = s.next_worse(static_cast<std::size_t>(i));
  }
  if (s.is_bid) {
    for (auto it = s.far.rbegin(); it != s.far.rend() && out.size() < max_levels; ++it) {
      out.emplace_back(it->first, it->second.total);
    }
  } else {
    for (auto it = s.far.begin(); it != s.far.end() && out.size() < max_levels; ++it) {
      out.emplace_back(it->first, it->second.total);
    }
  }
  return out;
}

std::size_t OrderBook::order_count() const { return index_.size(); }

bool OrderBook::contains(OrderId id) const { return index_.contains(id); }

bool OrderBook::rename(OrderId old_id, OrderId new_id) {
  const NodeIndex* found = index_.find(old_id);
  if (found == nullptr || index_.find(new_id) != nullptr) return false;
  const NodeIndex n = *found;
  index_.erase(old_id);
  index_.insert(new_id, n);
  nodes_[n].id = new_id;
  return true;
}

std::optional<OrderId> OrderBook::front(Side side) const {
  const BookSide& s = side_of(side);
  if (!s.has_orders()) return std::nullopt;
  return nodes_[s.levels[s.slot(s.best)].head].id;
}

std::optional<OrderInfo> OrderBook::order_info(OrderId id) const {
  const NodeIndex* found = index_.find(id);
  if (found == nullptr) return std::nullopt;
  const Node& node = nodes_[*found];
  std::size_t ahead = 0;
  for (NodeIndex n = node.prev; n != kNil; n = nodes_[n].prev) ++ahead;
  return OrderInfo{node.side, node.price, node.remaining, ahead};
}

bool OrderBook::orders_ahead(OrderId id, std::vector<std::pair<OrderId, Quantity>>& out) const {
  out.clear();
  const NodeIndex* found = index_.find(id);
  if (found == nullptr) return false;
  for (NodeIndex n = nodes_[*found].prev; n != kNil; n = nodes_[n].prev) {
    out.emplace_back(nodes_[n].id, nodes_[n].remaining);
  }
  std::reverse(out.begin(), out.end());
  return true;
}

std::size_t OrderBook::far_levels(Side side) const { return side_of(side).far.size(); }

}  // namespace alphaloop
