#pragma once

// Synthetic order flow for benchmarks.
//
// The whole stream is generated up front so that timing covers only the order
// book. Generation simulates the book (with MapOrderBook) to know which orders
// are still resting, so cancels can target live orders the way real flow does.

#include <algorithm>
#include <cstdint>
#include <random>
#include <string>
#include <unordered_map>
#include <utility>
#include <vector>

#include "alphaloop/map_order_book.hpp"
#include "alphaloop/types.hpp"

namespace alphaloop::bench {

struct Op {
  enum class Kind : std::uint8_t { Submit, Cancel };
  Kind kind;
  Order order;       // for Submit
  OrderId cancel_id; // for Cancel
};

struct FlowConfig {
  std::string name = "realistic";
  std::uint64_t seed = 42;
  std::size_t prefill_orders = 10'000;  // passive orders placed before timing
  std::size_t warmup_ops = 200'000;     // untimed flow after prefill, to reach steady state
  std::size_t ops = 2'000'000;          // timed operations
  int limit_pct = 45;                   // new limit orders
  int market_pct = 8;                   // new market orders; rest are cancels
  std::size_t cancel_depth_scale = 10'000;  // P(cancel hits a live order) = depth / scale, capped at 1
  double offset_p = 0.2;                // geometric parameter for distance from touch
  Price start_mid = 100'000;            // $1,000.00 at 1 tick = $0.01
  std::size_t mid_step_every = 500;     // mid-price random walk cadence
};

struct Flow {
  FlowConfig config;
  std::vector<Op> prefill;
  std::vector<Op> ops;
};

class FlowGenerator {
 public:
  explicit FlowGenerator(FlowConfig cfg) : cfg_(std::move(cfg)), rng_(cfg_.seed) {}

  Flow generate() {
    Flow flow;
    flow.config = cfg_;
    flow.prefill.reserve(cfg_.prefill_orders);
    flow.ops.reserve(cfg_.ops);

    for (std::size_t i = 0; i < cfg_.prefill_orders; ++i) {
      const Side side = coin_(rng_) ? Side::Buy : Side::Sell;
      // Strictly passive: bids below mid, asks above.
      const Price off = 1 + offset_(rng_);
      const Price price = side == Side::Buy ? mid_ - off : mid_ + off;
      flow.prefill.push_back(submit(Order{next_id_++, side, OrderType::Limit, price, qty_(rng_)}));
    }

    // Untimed warm-up, appended to the prefill, then the timed stream.
    flow.prefill.reserve(cfg_.prefill_orders + cfg_.warmup_ops);
    for (std::size_t i = 0; i < cfg_.warmup_ops; ++i) flow.prefill.push_back(next_op(i, false));
    for (std::size_t i = 0; i < cfg_.ops; ++i) flow.ops.push_back(next_op(i, true));
    return flow;
  }

  // Resting-order count over the timed stream (after each operation).
  std::size_t depth_min() const { return depth_min_; }
  std::size_t depth_max() const { return depth_max_; }
  double depth_mean() const { return cfg_.ops ? double(depth_sum_) / cfg_.ops : 0.0; }

 private:
  Op next_op(std::size_t i, bool timed) {
    std::uniform_int_distribution<int> pct(0, 99);
    std::uniform_int_distribution<int> step(-1, 1);
    std::uniform_int_distribution<Quantity> market_qty(1, 200);
    Op op;
    {
      if (i % cfg_.mid_step_every == 0) mid_ += step(rng_);
      const int roll = pct(rng_);
      if (roll < cfg_.limit_pct) {
        const Side side = coin_(rng_) ? Side::Buy : Side::Sell;
        // Offset 0 is marketable against the touch; larger offsets rest.
        const Price off = offset_(rng_);
        const Price price = side == Side::Buy ? mid_ + 1 - off : mid_ - 1 + off;
        op = submit(Order{next_id_++, side, OrderType::Limit, price, qty_(rng_)});
      } else if (roll < cfg_.limit_pct + cfg_.market_pct) {
        const Side side = coin_(rng_) ? Side::Buy : Side::Sell;
        op = submit(Order{next_id_++, side, OrderType::Market, 0, market_qty(rng_)});
      } else {
        op = cancel(pick_cancel_target());
      }
    }
    if (timed) {
      depth_min_ = std::min(depth_min_, live_.size());
      depth_max_ = std::max(depth_max_, live_.size());
      depth_sum_ += live_.size();
    }
    return op;
  }

  Op submit(const Order& order) {
    const auto trades = book_.submit(order);
    Quantity filled = 0;
    for (const Trade& t : trades) {
      filled += t.quantity;
      auto it = remaining_.find(t.maker_id);
      it->second -= t.quantity;
      if (it->second == 0) {
        remove_live(t.maker_id);
        remaining_.erase(it);
      }
    }
    if (order.type == OrderType::Limit && filled < order.quantity) {
      remaining_[order.id] = order.quantity - filled;
      live_pos_[order.id] = live_.size();
      live_.push_back(order.id);
    }
    return Op{Op::Kind::Submit, order, 0};
  }

  Op cancel(OrderId id) {
    if (book_.cancel(id)) {
      remove_live(id);
      remaining_.erase(id);
    }
    return Op{Op::Kind::Cancel, Order{}, id};
  }

  // A cancel targets a live order with probability depth / cancel_depth_scale
  // (capped at 1), otherwise any id (filled, cancelled or unknown). Fewer live
  // cancels when the book is thin and more when it is deep, so depth settles
  // at a stable level instead of draining or growing (measured: ~2,500 orders
  // for the default config).
  OrderId pick_cancel_target() {
    const double p_live = std::min(1.0, double(live_.size()) / double(cfg_.cancel_depth_scale));
    std::bernoulli_distribution live(p_live);
    if (!live_.empty() && live(rng_)) {
      std::uniform_int_distribution<std::size_t> pick(0, live_.size() - 1);
      return live_[pick(rng_)];
    }
    std::uniform_int_distribution<OrderId> any(1, next_id_);  // filled, cancelled or unknown
    return any(rng_);
  }

  void remove_live(OrderId id) {
    auto it = live_pos_.find(id);
    const std::size_t pos = it->second;
    const OrderId last = live_.back();
    live_[pos] = last;
    live_pos_[last] = pos;
    live_.pop_back();
    live_pos_.erase(it);
  }

  FlowConfig cfg_;
  std::mt19937_64 rng_;
  std::bernoulli_distribution coin_{0.5};
  std::geometric_distribution<Price> offset_{cfg_.offset_p};
  std::uniform_int_distribution<Quantity> qty_{1, 100};

  MapOrderBook book_;
  Price mid_ = cfg_.start_mid;
  OrderId next_id_ = 1;
  std::vector<OrderId> live_;
  std::unordered_map<OrderId, std::size_t> live_pos_;
  std::unordered_map<OrderId, Quantity> remaining_;
  std::size_t depth_min_ = SIZE_MAX, depth_max_ = 0;
  std::uint64_t depth_sum_ = 0;  // 64-bit even where size_t is 32-bit (WebAssembly)
};

}  // namespace alphaloop::bench
