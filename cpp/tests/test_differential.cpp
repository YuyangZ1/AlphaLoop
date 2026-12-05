// Randomized differential test: drive alphaloop::OrderBook and the naive
// ReferenceBook with the same random operation stream and require identical
// observable behaviour after every step.
//
// Runs are reproducible: each case uses a fixed seed, and failures report the
// seed and step. Set ALPHALOOP_FUZZ_OPS to run longer (e.g. 1000000).

#include <gtest/gtest.h>

#include <algorithm>
#include <cstdint>
#include <cstdlib>
#include <random>
#include <string>
#include <vector>

#include "alphaloop/order_book.hpp"
#include "reference_book.hpp"

using namespace alphaloop;
using alphaloop::testing::ReferenceBook;

namespace {

constexpr Price kMidPrice = 10'000;

std::size_t ops_per_run() {
  if (const char* env = std::getenv("ALPHALOOP_FUZZ_OPS")) {
    return static_cast<std::size_t>(std::strtoull(env, nullptr, 10));
  }
  return 20'000;
}

bool same_trades(const std::vector<Trade>& a, const std::vector<Trade>& b) {
  if (a.size() != b.size()) return false;
  for (std::size_t i = 0; i < a.size(); ++i) {
    if (a[i].maker_id != b[i].maker_id || a[i].taker_id != b[i].taker_id ||
        a[i].price != b[i].price || a[i].quantity != b[i].quantity) {
      return false;
    }
  }
  return true;
}

struct Mix {
  int limit_pct;     // new limit order
  int market_pct;    // new market order; remainder of 100 is cancels
  Price band = 20;   // limit prices drawn from [mid - band, mid + band]
};

// Share of cancels aimed at a live resting order (the rest target any id).
// Tuned so book depth stays bounded: at 20% or below the balanced flow's book
// grows without limit; at 40% it stays in the tens of orders.
constexpr int kLiveCancelPct = 40;

void run_differential(std::uint64_t seed, Mix mix) {
  std::mt19937_64 rng(seed);
  std::uniform_int_distribution<int> pct(0, 99);
  std::uniform_int_distribution<Price> price(kMidPrice - mix.band, kMidPrice + mix.band);
  std::uniform_int_distribution<Quantity> qty(1, 100);
  std::bernoulli_distribution buy(0.5);

  OrderBook book;
  ReferenceBook ref;
  OrderId next_id = 1;
  std::size_t total_trades = 0;
  std::size_t max_depth = 0;
  const std::size_t n_ops = ops_per_run();

  for (std::size_t step = 0; step < n_ops; ++step) {
    SCOPED_TRACE("seed=" + std::to_string(seed) + " step=" + std::to_string(step));
    const int roll = pct(rng);

    if (roll < mix.limit_pct + mix.market_pct) {
      const bool is_limit = roll < mix.limit_pct;
      const Order order{next_id++, buy(rng) ? Side::Buy : Side::Sell,
                        is_limit ? OrderType::Limit : OrderType::Market,
                        is_limit ? price(rng) : 0, qty(rng)};
      const auto got = book.submit(order);
      const auto want = ref.submit(order);
      ASSERT_TRUE(same_trades(got, want)) << "trades differ for order id " << order.id;
      total_trades += got.size();
    } else {
      // Either cancel a live resting order, which keeps book depth stable as
      // in real markets, or any id issued so far plus some never issued, which
      // exercises fully filled, already cancelled and unknown ids.
      OrderId target;
      if (ref.order_count() > 0 && pct(rng) < kLiveCancelPct) {
        std::uniform_int_distribution<std::size_t> pick(0, ref.order_count() - 1);
        target = ref.resting_id(pick(rng));
      } else {
        std::uniform_int_distribution<OrderId> id(1, next_id + 5);
        target = id(rng);
      }
      ASSERT_EQ(book.cancel(target), ref.cancel(target)) << "cancel id " << target;
    }

    ASSERT_EQ(book.best_bid(), ref.best_bid());
    ASSERT_EQ(book.best_ask(), ref.best_ask());
    ASSERT_EQ(book.order_count(), ref.order_count());
    max_depth = std::max(max_depth, book.order_count());

    if (step % 64 == 0) {
      for (Price p = kMidPrice - mix.band; p <= kMidPrice + mix.band; ++p) {
        ASSERT_EQ(book.volume_at(Side::Buy, p), ref.volume_at(Side::Buy, p)) << "bid p=" << p;
        ASSERT_EQ(book.volume_at(Side::Sell, p), ref.volume_at(Side::Sell, p)) << "ask p=" << p;
      }
    }
  }

  // Guard against a vacuous run that never matched anything.
  EXPECT_GT(total_trades, n_ops / 10) << "random stream produced too few trades";
  ::testing::Test::RecordProperty("seed_" + std::to_string(seed) + "_trades", std::to_string(total_trades));
  ::testing::Test::RecordProperty("seed_" + std::to_string(seed) + "_max_depth", std::to_string(max_depth));
}

}  // namespace

// Balanced flow: frequent crossing, partial fills and cancels.
TEST(Differential, BalancedFlow) {
  for (std::uint64_t seed : {1u, 2u, 3u, 4u, 5u}) {
    run_differential(seed, {60, 10});
    if (HasFatalFailure()) return;  // stop at the first failing seed
  }
}

// Cancel-heavy flow, close to real order books where most orders are cancelled.
TEST(Differential, CancelHeavyFlow) {
  for (std::uint64_t seed : {11u, 12u, 13u}) {
    run_differential(seed, {45, 5});
    if (HasFatalFailure()) return;  // stop at the first failing seed
  }
}

// Aggressive flow: many market orders sweeping several levels.
TEST(Differential, MarketHeavyFlow) {
  for (std::uint64_t seed : {21u, 22u, 23u}) {
    run_differential(seed, {55, 30});
    if (HasFatalFailure()) return;  // stop at the first failing seed
  }
}

// Narrow price band: few levels with long FIFO queues, stressing time
// priority, partial fills deep in a queue, and cancels from the middle.
TEST(Differential, DeepQueues) {
  for (std::uint64_t seed : {31u, 32u, 33u}) {
    run_differential(seed, {65, 10, /*band=*/3});
    if (HasFatalFailure()) return;  // stop at the first failing seed
  }
}
