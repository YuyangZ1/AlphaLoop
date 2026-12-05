#include "alphaloop/order_book.hpp"

#include <algorithm>
#include <stdexcept>

namespace alphaloop {

namespace {
constexpr Price kInitialHalfWindow = 2'048;  // ticks on each side of the first price
}

// ---- Price-level window -------------------------------------------------------

void OrderBook::BookSide::ensure(Price p) {
  if (contains(p)) return;
  if (levels.empty()) {
    base = p - kInitialHalfWindow;
    levels.assign(static_cast<std::size_t>(2 * kInitialHalfWindow), Level{});
    return;
  }
  // Grow geometrically so repeated drift costs amortized O(1) per tick.
  const Price old_lo = base;
  const Price old_hi = base + static_cast<Price>(levels.size());  // exclusive
  const Price span = old_hi - old_lo;
  Price lo = old_lo, hi = old_hi;
  if (p < lo) lo = std::min(p, old_lo - span);
  if (p >= hi) hi = std::max(p + 1, old_hi + span);
  if (static_cast<std::size_t>(hi - lo) > kMaxWindowTicks) {
    throw std::length_error("OrderBook: resting prices exceed the price window");
  }
  std::vector<Level> grown(static_cast<std::size_t>(hi - lo), Level{});
  std::copy(levels.begin(), levels.end(), grown.begin() + (old_lo - lo));
  levels.swap(grown);
  base = lo;
}

void OrderBook::BookSide::level_added(Price p) {
  if (nonempty == 0 || better(p, best)) best = p;
  ++nonempty;
}

void OrderBook::BookSide::level_removed(Price p) {
  --nonempty;
  if (nonempty == 0 || p != best) return;
  // Every other non-empty level is worse than the old best, so scanning away
  // from the touch finds the new best inside the window.
  const Price step = is_bid ? -1 : 1;
  Price q = p + step;
  while (at(q).head == kNil) q += step;
  best = q;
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

  while (remaining > 0 && opposite.nonempty > 0) {
    const Price price = opposite.best;
    // The book side's own ordering decides crossing: a limit strictly better
    // than the best opposite price (from that side's view) cannot trade.
    if (order.type == OrderType::Limit && opposite.better(order.price, price)) {
      break;
    }

    Level& level = opposite.at(price);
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
      opposite.level_removed(price);
    }
  }
  return remaining;
}

void OrderBook::rest(BookSide& own, const Order& order, Quantity remaining) {
  own.ensure(order.price);
  const NodeIndex n = allocate_node();
  Level& level = own.at(order.price);
  const bool was_empty = level.head == kNil;

  nodes_[n] = Node{order.id, remaining, order.price, level.tail, kNil, order.side};
  if (level.tail != kNil) {
    nodes_[level.tail].next = n;
  } else {
    level.head = n;
  }
  level.tail = n;
  level.total += remaining;
  index_.insert(order.id, n);

  if (was_empty) own.level_added(order.price);
}

void OrderBook::unlink(BookSide& side, NodeIndex n) {
  const Node& node = nodes_[n];
  Level& level = side.at(node.price);
  level.total -= node.remaining;

  if (node.prev != kNil) nodes_[node.prev].next = node.next; else level.head = node.next;
  if (node.next != kNil) nodes_[node.next].prev = node.prev; else level.tail = node.prev;

  const Price price = node.price;
  free_node(n);
  if (level.head == kNil) side.level_removed(price);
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
    rest(side_of(order.side), order, remaining);
  }
}

bool OrderBook::cancel(OrderId id) {
  const NodeIndex* found = index_.find(id);
  if (found == nullptr) {
    return false;
  }
  const NodeIndex n = *found;
  index_.erase(id);
  unlink(side_of(nodes_[n].side), n);
  return true;
}

std::optional<Price> OrderBook::best_bid() const {
  if (bids_.nonempty == 0) return std::nullopt;
  return bids_.best;
}

std::optional<Price> OrderBook::best_ask() const {
  if (asks_.nonempty == 0) return std::nullopt;
  return asks_.best;
}

Quantity OrderBook::volume_at(Side side, Price price) const {
  const BookSide& s = side == Side::Buy ? bids_ : asks_;
  return s.contains(price) ? s.at(price).total : 0;
}

std::size_t OrderBook::order_count() const { return index_.size(); }

}  // namespace alphaloop
