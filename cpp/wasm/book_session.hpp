#pragma once

// An interactive session around one OrderBook, for the browser demo.
//
// OrderBook exposes only what matching needs (best prices, volume at a price,
// order count). A depth ladder and a list of resting orders need more, so the
// session keeps a shadow record of every resting order, updated from the
// trades the engine reports. Every quantity shown in a ladder is read from
// the engine itself (volume_at); the shadow only says which prices to ask
// about. consistent() checks the shadow against the engine and is run after
// every step in the tests.
//
// The session also validates input, so a visitor cannot push a price outside
// the engine's tick window (OrderBook::kMaxWindowTicks).

#include <algorithm>
#include <cstdint>
#include <iterator>
#include <map>
#include <optional>
#include <random>
#include <string>
#include <vector>

#include "alphaloop/order_book.hpp"
#include "alphaloop/types.hpp"

namespace alphaloop::demo {

struct LevelView {
  Price price;
  Quantity quantity;   // from OrderBook::volume_at
  std::size_t orders;  // resting orders at this price
};

struct RestingView {
  OrderId id;
  Side side;
  Price price;
  Quantity remaining;
};

struct SubmitResult {
  bool ok = false;
  std::string error;  // set when ok is false
  OrderId id = 0;
  std::vector<Trade> trades;
  Quantity filled = 0;
  Quantity rested = 0;  // quantity left on the book (limit orders only)
};

// A trade with the side of the incoming order that caused it.
struct TapeTrade {
  Trade trade;
  Side aggressor;
};

struct FlowResult {
  std::size_t submitted = 0;
  std::size_t cancelled = 0;
  std::vector<TapeTrade> trades;
};

class BookSession {
 public:
  static constexpr Price kMinPrice = 1;           // $0.01 at 1 tick = $0.01
  static constexpr Price kMaxPrice = 1'000'000;   // $10,000.00; well inside the tick window
  static constexpr Quantity kMaxQuantity = 1'000'000;
  static constexpr Price kStartMid = 10'000;      // $100.00

  explicit BookSession(std::uint64_t seed = 7) : rng_(seed) {}

  SubmitResult submit(Side side, OrderType type, Price price, Quantity quantity) {
    SubmitResult r;
    if (quantity == 0 || quantity > kMaxQuantity) {
      r.error = "quantity must be between 1 and 1,000,000";
      return r;
    }
    if (type == OrderType::Limit && (price < kMinPrice || price > kMaxPrice)) {
      r.error = "price must be between 0.01 and 10,000.00";
      return r;
    }
    const Order order{next_id_++, side, type, type == OrderType::Limit ? price : 0, quantity};
    book_.submit(order, buf_);
    r.ok = true;
    r.id = order.id;
    for (const Trade& t : buf_) {
      r.filled += t.quantity;
      fill_maker(t);
    }
    r.trades = buf_;
    if (type == OrderType::Limit && r.filled < quantity) {
      r.rested = quantity - r.filled;
      add_resting(RestingView{order.id, side, order.price, r.rested});
    }
    return r;
  }

  bool cancel(OrderId id) {
    if (!book_.cancel(id)) return false;
    remove_resting(id);
    return true;
  }

  // Up to max_levels non-empty levels, best price first.
  std::vector<LevelView> depth(Side side, std::size_t max_levels) const {
    std::vector<LevelView> out;
    auto emit = [&](Price p, std::size_t n) {
      out.push_back(LevelView{p, book_.volume_at(side, p), n});
      return out.size() < max_levels;
    };
    if (max_levels == 0) return out;
    if (side == Side::Buy) {
      for (auto it = bid_orders_.rbegin(); it != bid_orders_.rend(); ++it)
        if (!emit(it->first, it->second)) break;
    } else {
      for (auto it = ask_orders_.begin(); it != ask_orders_.end(); ++it)
        if (!emit(it->first, it->second)) break;
    }
    return out;
  }

  // Resting orders in submission order.
  std::vector<RestingView> resting() const {
    std::vector<RestingView> out;
    out.reserve(resting_.size());
    for (const auto& [id, r] : resting_) out.push_back(r);
    return out;
  }

  std::optional<RestingView> find(OrderId id) const {
    auto it = resting_.find(id);
    if (it == resting_.end()) return std::nullopt;
    return it->second;
  }

  // Passive orders on both sides of kStartMid, so the book opens with depth.
  void seed_book(std::size_t orders) {
    std::geometric_distribution<Price> off(0.22);
    std::uniform_int_distribution<Quantity> qty(1, 20);
    std::bernoulli_distribution coin(0.5);
    for (std::size_t i = 0; i < orders; ++i) {
      const bool buy = coin(rng_);
      const Price d = 1 + off(rng_);
      submit(buy ? Side::Buy : Side::Sell, OrderType::Limit,
             buy ? kStartMid - d : kStartMid + d, 10 * qty(rng_));
    }
  }

  // Random flow around the current mid: limit orders (some marketable),
  // market orders, and cancels of resting orders. As in the benchmark's
  // generator, a cancel is more likely when the book is deep (probability
  // depth / kCancelDepthScale), so depth stays near the opening book instead
  // of draining (measured: 54-85 resting orders over 20,000 operations,
  // seeds 1, 2, 7).
  static constexpr std::size_t kCancelDepthScale = 140;

  FlowResult random_flow(std::size_t ops) {
    FlowResult out;
    std::uniform_int_distribution<int> pct(0, 99);
    std::geometric_distribution<Price> off(0.3);
    std::uniform_int_distribution<Quantity> limit_qty(1, 20);
    std::uniform_int_distribution<Quantity> market_qty(1, 8);
    std::bernoulli_distribution coin(0.5);
    for (std::size_t i = 0; i < ops; ++i) {
      const int roll = pct(rng_);
      const Side side = coin(rng_) ? Side::Buy : Side::Sell;
      const double p_cancel = std::min(1.0, double(resting_.size()) / double(kCancelDepthScale));
      if (roll < 30 && !resting_.empty() && std::bernoulli_distribution(p_cancel)(rng_)) {
        std::uniform_int_distribution<std::size_t> pick(0, resting_.size() - 1);
        auto it = std::next(resting_.begin(), static_cast<std::ptrdiff_t>(pick(rng_)));
        cancel(it->first);
        ++out.cancelled;
        continue;
      }
      SubmitResult r;
      if (roll < 42) {
        r = submit(side, OrderType::Market, 0, 10 * market_qty(rng_));
      } else {
        const Price mid = this->mid();
        const Price d = off(rng_);  // 0 crosses the spread
        const Price p = side == Side::Buy ? mid + 1 - d : mid - 1 + d;
        r = submit(side, OrderType::Limit, std::clamp(p, kMinPrice, kMaxPrice), 10 * limit_qty(rng_));
      }
      ++out.submitted;
      for (const Trade& t : r.trades) out.trades.push_back(TapeTrade{t, side});
    }
    return out;
  }

  // Midpoint of the touch, falling back to one side or the starting mid.
  Price mid() const {
    const auto b = book_.best_bid(), a = book_.best_ask();
    if (b && a) return (*b + *a) / 2;
    if (b) return *b;
    if (a) return *a;
    return kStartMid;
  }

  // True if the shadow record agrees with the engine: same order count, same
  // best prices, and the same total quantity at every shadowed price.
  bool consistent() const {
    if (book_.order_count() != resting_.size()) return false;
    std::map<Price, Quantity> bid_qty, ask_qty;
    for (const auto& [id, r] : resting_) (r.side == Side::Buy ? bid_qty : ask_qty)[r.price] += r.remaining;
    auto check = [&](Side side, const std::map<Price, Quantity>& qty, const std::map<Price, std::size_t>& orders) {
      if (qty.size() != orders.size()) return false;
      for (const auto& [p, q] : qty)
        if (book_.volume_at(side, p) != q) return false;
      return true;
    };
    if (!check(Side::Buy, bid_qty, bid_orders_) || !check(Side::Sell, ask_qty, ask_orders_)) return false;
    const std::optional<Price> bb = bid_orders_.empty() ? std::nullopt : std::optional<Price>(bid_orders_.rbegin()->first);
    const std::optional<Price> ba = ask_orders_.empty() ? std::nullopt : std::optional<Price>(ask_orders_.begin()->first);
    return bb == book_.best_bid() && ba == book_.best_ask();
  }

  const OrderBook& book() const { return book_; }

 private:
  void add_resting(const RestingView& r) {
    resting_.emplace(r.id, r);
    ++orders_at(r.side)[r.price];
  }

  void remove_resting(OrderId id) {
    auto it = resting_.find(id);
    auto& levels = orders_at(it->second.side);
    auto lv = levels.find(it->second.price);
    if (--lv->second == 0) levels.erase(lv);
    resting_.erase(it);
  }

  void fill_maker(const Trade& t) {
    auto it = resting_.find(t.maker_id);
    it->second.remaining -= t.quantity;
    if (it->second.remaining == 0) remove_resting(t.maker_id);
  }

  std::map<Price, std::size_t>& orders_at(Side s) { return s == Side::Buy ? bid_orders_ : ask_orders_; }

  OrderBook book_;
  std::vector<Trade> buf_;
  std::mt19937_64 rng_;
  OrderId next_id_ = 1;
  std::map<OrderId, RestingView> resting_;            // ordered by id = submission order
  std::map<Price, std::size_t> bid_orders_, ask_orders_;  // resting orders per price
};

}  // namespace alphaloop::demo
