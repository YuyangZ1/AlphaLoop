// BookSession is the layer the browser demo talks to (cpp/wasm/). These tests
// run natively, in the same suites and sanitizer builds as the engine, so the
// code compiled to WebAssembly is checked before it is shipped.

#include <gtest/gtest.h>

#include "book_session.hpp"
#include "speed_test.hpp"

using namespace alphaloop;
using namespace alphaloop::demo;

TEST(BookSession, StartsEmpty) {
  BookSession s;
  EXPECT_TRUE(s.depth(Side::Buy, 10).empty());
  EXPECT_TRUE(s.depth(Side::Sell, 10).empty());
  EXPECT_TRUE(s.resting().empty());
  EXPECT_EQ(s.mid(), BookSession::kStartMid);
  EXPECT_TRUE(s.consistent());
}

TEST(BookSession, LimitOrderRestsAndAppearsInDepth) {
  BookSession s;
  const auto a = s.submit(Side::Buy, OrderType::Limit, 9'990, 30);
  const auto b = s.submit(Side::Buy, OrderType::Limit, 9'990, 20);
  ASSERT_TRUE(a.ok && b.ok);
  EXPECT_EQ(a.rested, 30u);
  EXPECT_TRUE(a.trades.empty());
  const auto bids = s.depth(Side::Buy, 10);
  ASSERT_EQ(bids.size(), 1u);
  EXPECT_EQ(bids[0].price, 9'990);
  EXPECT_EQ(bids[0].quantity, 50u);
  EXPECT_EQ(bids[0].orders, 2u);
  EXPECT_TRUE(s.consistent());
}

TEST(BookSession, CrossingOrderFillsMakersAndRestsRemainder) {
  BookSession s;
  const auto maker = s.submit(Side::Sell, OrderType::Limit, 10'001, 40);
  const auto taker = s.submit(Side::Buy, OrderType::Limit, 10'002, 100);
  ASSERT_TRUE(taker.ok);
  ASSERT_EQ(taker.trades.size(), 1u);
  EXPECT_EQ(taker.trades[0].maker_id, maker.id);
  EXPECT_EQ(taker.trades[0].price, 10'001);  // maker's price
  EXPECT_EQ(taker.filled, 40u);
  EXPECT_EQ(taker.rested, 60u);
  EXPECT_FALSE(s.find(maker.id).has_value());
  ASSERT_TRUE(s.find(taker.id).has_value());
  EXPECT_EQ(s.find(taker.id)->remaining, 60u);
  EXPECT_EQ(s.book().best_bid(), 10'002);
  EXPECT_TRUE(s.consistent());
}

TEST(BookSession, PartialFillShrinksMakerInShadow) {
  BookSession s;
  const auto maker = s.submit(Side::Sell, OrderType::Limit, 10'001, 40);
  s.submit(Side::Buy, OrderType::Market, 0, 15);
  ASSERT_TRUE(s.find(maker.id).has_value());
  EXPECT_EQ(s.find(maker.id)->remaining, 25u);
  EXPECT_EQ(s.depth(Side::Sell, 1)[0].quantity, 25u);
  EXPECT_TRUE(s.consistent());
}

TEST(BookSession, MarketOrderSweepsLevelsAndNeverRests) {
  BookSession s;
  s.submit(Side::Sell, OrderType::Limit, 10'001, 10);
  s.submit(Side::Sell, OrderType::Limit, 10'003, 10);
  const auto m = s.submit(Side::Buy, OrderType::Market, 0, 50);
  ASSERT_TRUE(m.ok);
  EXPECT_EQ(m.trades.size(), 2u);
  EXPECT_EQ(m.filled, 20u);
  EXPECT_EQ(m.rested, 0u);
  EXPECT_FALSE(s.find(m.id).has_value());
  EXPECT_EQ(s.book().order_count(), 0u);
  EXPECT_TRUE(s.consistent());
}

TEST(BookSession, CancelRemovesOnlyRestingOrders) {
  BookSession s;
  const auto a = s.submit(Side::Buy, OrderType::Limit, 9'990, 30);
  EXPECT_TRUE(s.cancel(a.id));
  EXPECT_FALSE(s.cancel(a.id));
  EXPECT_FALSE(s.cancel(999));
  EXPECT_TRUE(s.depth(Side::Buy, 10).empty());
  EXPECT_TRUE(s.consistent());
}

TEST(BookSession, RejectsInvalidInputWithoutTouchingTheBook) {
  BookSession s;
  EXPECT_FALSE(s.submit(Side::Buy, OrderType::Limit, 9'990, 0).ok);
  EXPECT_FALSE(s.submit(Side::Buy, OrderType::Limit, 9'990, BookSession::kMaxQuantity + 1).ok);
  EXPECT_FALSE(s.submit(Side::Buy, OrderType::Limit, 0, 10).ok);
  EXPECT_FALSE(s.submit(Side::Sell, OrderType::Limit, BookSession::kMaxPrice + 1, 10).ok);
  EXPECT_EQ(s.book().order_count(), 0u);
  // Rejected orders do not consume ids, and the price limits themselves are valid.
  EXPECT_EQ(s.submit(Side::Buy, OrderType::Limit, BookSession::kMinPrice, 1).id, 1u);
  EXPECT_TRUE(s.submit(Side::Sell, OrderType::Limit, BookSession::kMaxPrice, 1).ok);
  EXPECT_TRUE(s.consistent());
}

TEST(BookSession, DepthIsBestFirstAndCapped) {
  BookSession s;
  for (Price p : {9'995, 9'999, 9'990, 9'997}) s.submit(Side::Buy, OrderType::Limit, p, 10);
  for (Price p : {10'004, 10'001, 10'009}) s.submit(Side::Sell, OrderType::Limit, p, 10);
  const auto bids = s.depth(Side::Buy, 3);
  ASSERT_EQ(bids.size(), 3u);
  EXPECT_EQ(bids[0].price, 9'999);
  EXPECT_EQ(bids[1].price, 9'997);
  EXPECT_EQ(bids[2].price, 9'995);
  const auto asks = s.depth(Side::Sell, 10);
  ASSERT_EQ(asks.size(), 3u);
  EXPECT_EQ(asks[0].price, 10'001);
  EXPECT_EQ(asks[2].price, 10'009);
  EXPECT_TRUE(s.depth(Side::Buy, 0).empty());
}

TEST(BookSession, SeededBookHasBothSidesAndNoCross) {
  BookSession s(7);
  s.seed_book(60);
  EXPECT_EQ(s.book().order_count(), 60u);
  ASSERT_TRUE(s.book().best_bid() && s.book().best_ask());
  EXPECT_LT(*s.book().best_bid(), *s.book().best_ask());
  EXPECT_TRUE(s.consistent());
}

// The shadow record must agree with the engine after every step of a long
// random stream, including sweeps, partial fills and cancels.
TEST(BookSession, ShadowMatchesEngineOverRandomFlow) {
  for (std::uint64_t seed : {1u, 2u, 3u}) {
    BookSession s(seed);
    s.seed_book(60);
    std::size_t trades = 0;
    for (int i = 0; i < 20'000; ++i) {
      trades += s.random_flow(1).trades.size();
      ASSERT_TRUE(s.consistent()) << "seed=" << seed << " step=" << i;
    }
    EXPECT_GT(trades, 1'000u) << "seed=" << seed;  // the flow does trade
  }
}

TEST(SpeedTest, BothBooksProduceTheSameTrades) {
  const SpeedResult r = speed_test(50'000, 42);
  EXPECT_EQ(r.ops, 50'000u);
  EXPECT_GT(r.depth_mean, 0.0);
  EXPECT_GT(r.baseline.checksum, 0u);
  EXPECT_EQ(r.baseline.checksum, r.optimized.checksum);
  EXPECT_GT(r.optimized.mops, 0.0);
}
