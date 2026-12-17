#pragma once

// A deliberately naive order book used only as a test oracle.
//
// Every resting order lives in one flat vector. Each operation scans the whole
// vector, so the logic is short enough to check by eye. It is far too slow for
// real use, which is the point: it shares no data structures or code paths
// with alphaloop::OrderBook.

#include <algorithm>
#include <cstdint>
#include <map>
#include <optional>
#include <utility>
#include <vector>

#include "alphaloop/types.hpp"

namespace alphaloop::testing {

class ReferenceBook {
 public:
  std::vector<Trade> submit(const Order& order) {
    std::vector<Trade> trades;
    if (order.quantity == 0) return trades;

    Quantity remaining = order.quantity;
    while (remaining > 0) {
      const int best = best_opposite(order);
      if (best < 0) break;

      Resting& maker = book_[best];
      const Quantity fill = std::min(remaining, maker.remaining);
      trades.push_back(Trade{maker.id, order.id, maker.price, fill});
      remaining -= fill;
      maker.remaining -= fill;
      if (maker.remaining == 0) book_.erase(book_.begin() + best);
    }

    if (order.type == OrderType::Limit && remaining > 0) {
      book_.push_back(Resting{order.id, order.side, order.price, remaining, seq_++});
    }
    return trades;
  }

  // Feed events, without matching (OrderBook::add, reduce, replace).
  bool add(OrderId id, Side side, Price price, Quantity quantity) {
    if (quantity == 0 || find(id) != book_.end()) return false;
    book_.push_back(Resting{id, side, price, quantity, seq_++});
    return true;
  }

  Quantity reduce(OrderId id, Quantity quantity) {
    auto it = find(id);
    if (it == book_.end()) return 0;
    const Quantity taken = std::min(quantity, it->remaining);
    it->remaining -= taken;
    if (it->remaining == 0) book_.erase(it);
    return taken;
  }

  bool replace(OrderId old_id, OrderId new_id, Price price, Quantity quantity) {
    auto it = find(old_id);
    if (it == book_.end() || quantity == 0) return false;
    if (new_id != old_id && find(new_id) != book_.end()) return false;
    const Side side = it->side;
    book_.erase(it);
    book_.push_back(Resting{new_id, side, price, quantity, seq_++});
    return true;
  }

  // Non-empty levels of one side, best first, as (price, total).
  std::vector<std::pair<Price, Quantity>> depth(Side side, std::size_t max_levels) const {
    std::map<Price, Quantity> by_price;
    for (const Resting& r : book_) {
      if (r.side == side) by_price[r.price] += r.remaining;
    }
    std::vector<std::pair<Price, Quantity>> out(by_price.begin(), by_price.end());
    if (side == Side::Buy) std::reverse(out.begin(), out.end());
    if (out.size() > max_levels) out.resize(max_levels);
    return out;
  }

  bool cancel(OrderId id) {
    auto it = std::find_if(book_.begin(), book_.end(),
                           [id](const Resting& r) { return r.id == id; });
    if (it == book_.end()) return false;
    book_.erase(it);
    return true;
  }

  std::optional<Price> best_bid() const { return best_price(Side::Buy); }
  std::optional<Price> best_ask() const { return best_price(Side::Sell); }

  Quantity volume_at(Side side, Price price) const {
    Quantity total = 0;
    for (const Resting& r : book_) {
      if (r.side == side && r.price == price) total += r.remaining;
    }
    return total;
  }

  std::size_t order_count() const { return book_.size(); }

  // Test helper: id of the i-th resting order (0 <= i < order_count()).
  OrderId resting_id(std::size_t i) const { return book_[i].id; }

 private:
  struct Resting {
    OrderId id;
    Side side;
    Price price;
    Quantity remaining;
    std::uint64_t seq;  // arrival order, for time priority
  };

  // Index of the resting order `order` should trade with next, or -1.
  int best_opposite(const Order& order) const {
    int best = -1;
    for (int i = 0; i < static_cast<int>(book_.size()); ++i) {
      const Resting& r = book_[i];
      if (r.side == order.side) continue;
      if (order.type == OrderType::Limit) {
        const bool crosses =
            order.side == Side::Buy ? r.price <= order.price : r.price >= order.price;
        if (!crosses) continue;
      }
      if (best < 0 || better(r, book_[best])) best = i;
    }
    return best;
  }

  // Price priority, then time priority.
  static bool better(const Resting& a, const Resting& b) {
    if (a.price != b.price) {
      return a.side == Side::Buy ? a.price > b.price : a.price < b.price;
    }
    return a.seq < b.seq;
  }

  std::optional<Price> best_price(Side side) const {
    std::optional<Price> best;
    for (const Resting& r : book_) {
      if (r.side != side) continue;
      if (!best || (side == Side::Buy ? r.price > *best : r.price < *best)) best = r.price;
    }
    return best;
  }

  std::vector<Resting>::iterator find(OrderId id) {
    return std::find_if(book_.begin(), book_.end(), [id](const Resting& r) { return r.id == id; });
  }
  std::vector<Resting>::const_iterator find(OrderId id) const {
    return std::find_if(book_.begin(), book_.end(), [id](const Resting& r) { return r.id == id; });
  }

  std::vector<Resting> book_;
  std::uint64_t seq_ = 0;
};

}  // namespace alphaloop::testing
