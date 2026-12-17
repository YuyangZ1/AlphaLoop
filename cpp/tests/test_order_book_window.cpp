// Tests specific to OrderBook's price levels (D-019): a window of levels around
// the best price, a bitmap of its non-empty levels, and a sorted map beyond it.
// Every scenario is also checked against MapOrderBook, which has no window.

#include <gtest/gtest.h>

#include <limits>
#include <random>
#include <stdexcept>
#include <string>

#include "alphaloop/map_order_book.hpp"
#include "alphaloop/order_book.hpp"

using namespace alphaloop;

namespace {

Order limit(OrderId id, Side side, Price price, Quantity qty) {
  return Order{id, side, OrderType::Limit, price, qty};
}
Order market(OrderId id, Side side, Quantity qty) { return Order{id, side, OrderType::Market, 0, qty}; }

// The whole book of both implementations, side by side.
void expect_same(const OrderBook& a, const MapOrderBook& b, const std::string& where) {
  SCOPED_TRACE(where);
  EXPECT_EQ(a.best_bid(), b.best_bid());
  EXPECT_EQ(a.best_ask(), b.best_ask());
  EXPECT_EQ(a.order_count(), b.order_count());
  EXPECT_EQ(a.depth(Side::Buy, 1'000'000), b.depth(Side::Buy, 1'000'000));
  EXPECT_EQ(a.depth(Side::Sell, 1'000'000), b.depth(Side::Sell, 1'000'000));
}

}  // namespace

TEST(OrderBookWindow, RejectsInvalidWindowSizes) {
  for (std::size_t w : {0u, 1u, 32u, 63u, 100u, 4'095u}) {
    EXPECT_THROW(OrderBook{w}, std::invalid_argument) << w;
  }
  EXPECT_EQ(OrderBook{64}.window_levels(), 64u);
  EXPECT_EQ(OrderBook{}.window_levels(), OrderBook::kDefaultWindowLevels);
}

TEST(OrderBookWindow, StubQuotesFarFromTheMarket) {
  // The real-day case: a quote at $199,999.99 rests beside one at $30, and a
  // bid a hundredth of a cent above zero below the market.
  OrderBook book;
  book.submit(limit(1, Side::Sell, 300'000, 10));         // $30.0000
  book.submit(limit(2, Side::Sell, 1'999'999'900, 100));  // $199,999.99
  book.submit(limit(3, Side::Buy, 299'900, 10));
  book.submit(limit(4, Side::Buy, 1, 100));               // $0.0001
  EXPECT_EQ(book.best_ask(), 300'000);
  EXPECT_EQ(book.best_bid(), 299'900);
  EXPECT_EQ(book.far_levels(Side::Sell), 1u);
  EXPECT_EQ(book.far_levels(Side::Buy), 1u);
  EXPECT_EQ(book.volume_at(Side::Sell, 1'999'999'900), 100u);
  EXPECT_EQ(book.volume_at(Side::Buy, 1), 100u);

  // Taking the $30 offer leaves the stub as the best ask.
  const auto trades = book.submit(market(5, Side::Buy, 10));
  ASSERT_EQ(trades.size(), 1u);
  EXPECT_EQ(book.best_ask(), 1'999'999'900);
  EXPECT_EQ(book.far_levels(Side::Sell), 0u);  // the window moved to it

  // A new offer near the market is the best again; the stub goes back out.
  book.submit(limit(6, Side::Sell, 300'100, 5));
  EXPECT_EQ(book.best_ask(), 300'100);
  EXPECT_EQ(book.far_levels(Side::Sell), 1u);
  EXPECT_EQ(book.volume_at(Side::Sell, 1'999'999'900), 100u);
}

TEST(OrderBookWindow, AnyInt64PriceCanRest) {
  OrderBook book;
  const Price lo = std::numeric_limits<Price>::min() / 4;
  const Price hi = std::numeric_limits<Price>::max() / 4;
  book.submit(limit(1, Side::Buy, 0, 10));
  book.submit(limit(2, Side::Buy, hi, 20));
  book.submit(limit(3, Side::Buy, lo, 30));
  EXPECT_EQ(book.best_bid(), hi);
  EXPECT_EQ(book.order_count(), 3u);
  EXPECT_TRUE(book.cancel(2));
  EXPECT_EQ(book.best_bid(), 0);
  EXPECT_TRUE(book.cancel(1));
  EXPECT_EQ(book.best_bid(), lo);
}

TEST(OrderBookWindow, SweepAcrossWindowAndMapInPriceOrder) {
  OrderBook book(64);
  MapOrderBook ref;
  // Bids every 10 ticks over 2,000 ticks: most of them outside a 64-level window.
  OrderId id = 1;
  for (Price p = 10'000; p < 12'000; p += 10) {
    book.submit(limit(id, Side::Buy, p, 1 + p % 7));
    ref.submit(limit(id, Side::Buy, p, 1 + p % 7));
    ++id;
  }
  EXPECT_GT(book.far_levels(Side::Buy), 100u);
  expect_same(book, ref, "after resting");
  // A market sell for everything takes the levels best first.
  const auto got = book.submit(market(id, Side::Sell, 1'000'000));
  const auto want = ref.submit(market(id, Side::Sell, 1'000'000));
  ASSERT_EQ(got.size(), want.size());
  for (std::size_t i = 0; i < got.size(); ++i) {
    ASSERT_EQ(got[i].price, want[i].price) << i;
    ASSERT_EQ(got[i].maker_id, want[i].maker_id) << i;
  }
  EXPECT_EQ(book.order_count(), 0u);
  EXPECT_EQ(book.far_levels(Side::Buy), 0u);
}

TEST(OrderBookWindow, DriftingMarketMovesTheWindow) {
  OrderBook book(64);
  MapOrderBook ref;
  // The touch climbs 5,000 ticks, far past the window, while old orders stay.
  OrderId id = 1;
  for (Price mid = 1'000; mid < 6'000; mid += 50) {
    for (Price off : {1, 2, 3}) {
      book.add(id, Side::Buy, mid - off, 10);
      ref.add(id, Side::Buy, mid - off, 10);
      ++id;
      book.add(id, Side::Sell, mid + off, 10);
      ref.add(id, Side::Sell, mid + off, 10);
      ++id;
    }
  }
  EXPECT_GT(book.recenters(), 50u);
  expect_same(book, ref, "after the climb");
  // Cancel the newest orders: the best falls back through the map.
  for (OrderId k = id - 1; k > id - 200; --k) {
    ASSERT_EQ(book.cancel(k), ref.cancel(k));
    ASSERT_EQ(book.best_bid(), ref.best_bid()) << k;
    ASSERT_EQ(book.best_ask(), ref.best_ask()) << k;
  }
  expect_same(book, ref, "after the cancels");
}

TEST(OrderBookWindow, WindowMovesRarelyWhenTheTouchCreeps) {
  // The window is centred on the new best, so a touch moving one tick at a
  // time, in either direction, moves it once per half a window at most. A
  // window placed with the best at its edge would move on every tick.
  OrderBook book(64);
  constexpr Price kTicks = 1'000;
  for (Price k = 0; k < kTicks; ++k) {
    book.add(static_cast<OrderId>(2 * k + 1), Side::Buy, 10'000 + k, 1);   // bids climb
    book.add(static_cast<OrderId>(2 * k + 2), Side::Sell, 30'000 - k, 1);  // asks fall
  }
  EXPECT_EQ(book.best_bid(), 10'000 + kTicks - 1);
  EXPECT_EQ(book.best_ask(), 30'000 - kTicks + 1);
  // One move per 32 ticks per side, plus each side's first window.
  EXPECT_LE(book.recenters(), 2 * (kTicks / 32 + 2));
}

TEST(OrderBookWindow, LevelAtTheWindowEdges) {
  // Prices exactly at the first and last slot, and one past each.
  OrderBook book(64);
  MapOrderBook ref;
  book.add(1, Side::Sell, 1'000, 1);  // window [968, 1032)
  ref.add(1, Side::Sell, 1'000, 1);
  OrderId id = 2;
  for (Price p : {967, 968, 1'031, 1'032, 1'001, 999}) {
    book.add(id, Side::Sell, p, 2);
    ref.add(id, Side::Sell, p, 2);
    ++id;
  }
  expect_same(book, ref, "edges");
  for (OrderId k = 1; k < id; ++k) {
    ASSERT_TRUE(book.cancel(k));
    ASSERT_TRUE(ref.cancel(k));
    expect_same(book, ref, "cancel " + std::to_string(k));
  }
}

TEST(OrderBookWindow, VolumeAndDepthOfEmptyAndFarPrices) {
  OrderBook book(64);
  EXPECT_EQ(book.volume_at(Side::Buy, 123), 0u);  // no window yet
  EXPECT_TRUE(book.depth(Side::Buy, 10).empty());
  book.submit(limit(1, Side::Buy, 10'000, 10));
  book.submit(limit(2, Side::Buy, 5'000, 7));
  EXPECT_EQ(book.volume_at(Side::Buy, 10'000'000), 0u);
  EXPECT_EQ(book.volume_at(Side::Buy, 5'000), 7u);
  EXPECT_EQ(book.volume_at(Side::Buy, 5'001), 0u);
  const auto d = book.depth(Side::Buy, 10);
  ASSERT_EQ(d.size(), 2u);
  EXPECT_EQ(d[0], (std::pair<Price, Quantity>{10'000, 10}));
  EXPECT_EQ(d[1], (std::pair<Price, Quantity>{5'000, 7}));
  EXPECT_EQ(book.depth(Side::Buy, 1).size(), 1u);
  EXPECT_TRUE(book.depth(Side::Buy, 0).empty());
}

TEST(OrderBookWindow, RandomFarAndNearPricesAgreeWithTheMapBook) {
  // Mostly near a wandering mid, sometimes very far, with every operation.
  for (std::uint64_t seed : {1u, 2u, 3u}) {
    std::mt19937_64 rng(seed);
    OrderBook book(64);
    MapOrderBook ref;
    Price mid = 100'000;
    OrderId next = 1;
    std::vector<OrderId> live;
    for (int step = 0; step < 20'000; ++step) {
      SCOPED_TRACE("seed " + std::to_string(seed) + " step " + std::to_string(step));
      if (step % 100 == 0) mid += static_cast<Price>(rng() % 401) - 200;
      const int roll = static_cast<int>(rng() % 100);
      const Side side = rng() % 2 ? Side::Buy : Side::Sell;
      Price price = mid + (side == Side::Buy ? -1 : 1) * static_cast<Price>(rng() % 40);
      if (rng() % 50 == 0) price = side == Side::Buy ? static_cast<Price>(rng() % 100) : 2'000'000'000 - static_cast<Price>(rng() % 100);
      const Quantity qty = 1 + rng() % 50;
      if (roll < 40) {
        ASSERT_EQ(book.add(next, side, price, qty), ref.add(next, side, price, qty));
        live.push_back(next++);
      } else if (roll < 55) {
        const auto a = book.submit(limit(next, side, price, qty));
        const auto b = ref.submit(limit(next, side, price, qty));
        ASSERT_EQ(a.size(), b.size());
        live.push_back(next++);
      } else if (!live.empty()) {
        const std::size_t k = rng() % live.size();
        const OrderId target = live[k];
        if (roll < 70) {
          ASSERT_EQ(book.reduce(target, qty), ref.reduce(target, qty));
        } else if (roll < 85) {
          ASSERT_EQ(book.replace(target, next, price, qty), ref.replace(target, next, price, qty));
          live[k] = next++;
        } else {
          ASSERT_EQ(book.cancel(target), ref.cancel(target));
          live[k] = live.back();
          live.pop_back();
        }
      }
      ASSERT_EQ(book.best_bid(), ref.best_bid());
      ASSERT_EQ(book.best_ask(), ref.best_ask());
      ASSERT_EQ(book.order_count(), ref.order_count());
      if (step % 500 == 0) {
        expect_same(book, ref, "full book");
        if (HasFailure()) return;
      }
    }
    EXPECT_GT(book.recenters(), 10u);
  }
}
