// Stage-1 specification for OrderBook matching.
// Each test pins down one rule of price-time priority matching.

#include <gtest/gtest.h>

#include <vector>

#include "book_types.hpp"

using namespace alphaloop;

namespace {

Order limit(OrderId id, Side side, Price price, Quantity qty) {
  return Order{id, side, OrderType::Limit, price, qty};
}

Order market(OrderId id, Side side, Quantity qty) {
  return Order{id, side, OrderType::Market, 0, qty};
}

void expect_trade(const Trade& t, OrderId maker, OrderId taker, Price price,
                  Quantity qty) {
  EXPECT_EQ(t.maker_id, maker);
  EXPECT_EQ(t.taker_id, taker);
  EXPECT_EQ(t.price, price);
  EXPECT_EQ(t.quantity, qty);
}

}  // namespace

template <class Book>
class Matching : public ::testing::Test {};
TYPED_TEST_SUITE(Matching, alphaloop::testing::BookTypes, alphaloop::testing::BookName);

// ---- Resting ---------------------------------------------------------------

TYPED_TEST(Matching, NonCrossingLimitOrderRests) {
  TypeParam book;
  auto trades = book.submit(limit(1, Side::Buy, 10'000, 100));

  EXPECT_TRUE(trades.empty());
  EXPECT_EQ(book.best_bid(), 10'000);
  EXPECT_FALSE(book.best_ask().has_value());
  EXPECT_EQ(book.volume_at(Side::Buy, 10'000), 100u);
  EXPECT_EQ(book.order_count(), 1u);
}

TYPED_TEST(Matching, BestBidIsHighestAndBestAskIsLowest) {
  TypeParam book;
  book.submit(limit(1, Side::Buy, 9'990, 10));
  book.submit(limit(2, Side::Buy, 9'995, 10));
  book.submit(limit(3, Side::Sell, 10'010, 10));
  book.submit(limit(4, Side::Sell, 10'005, 10));

  EXPECT_EQ(book.best_bid(), 9'995);
  EXPECT_EQ(book.best_ask(), 10'005);
}

TYPED_TEST(Matching, OrdersAtSamePriceAggregateVolume) {
  TypeParam book;
  book.submit(limit(1, Side::Sell, 10'000, 30));
  book.submit(limit(2, Side::Sell, 10'000, 20));

  EXPECT_EQ(book.volume_at(Side::Sell, 10'000), 50u);
  EXPECT_EQ(book.order_count(), 2u);
}

// ---- Crossing --------------------------------------------------------------

TYPED_TEST(Matching, CrossingLimitTradesAtMakerPrice) {
  TypeParam book;
  book.submit(limit(1, Side::Sell, 10'000, 100));
  auto trades = book.submit(limit(2, Side::Buy, 10'010, 100));

  ASSERT_EQ(trades.size(), 1u);
  expect_trade(trades[0], /*maker=*/1, /*taker=*/2, 10'000, 100);
  EXPECT_EQ(book.order_count(), 0u);
  EXPECT_FALSE(book.best_bid().has_value());
  EXPECT_FALSE(book.best_ask().has_value());
}

TYPED_TEST(Matching, TakerRemainderRestsAfterPartialFill) {
  TypeParam book;
  book.submit(limit(1, Side::Sell, 10'000, 40));
  auto trades = book.submit(limit(2, Side::Buy, 10'000, 100));

  ASSERT_EQ(trades.size(), 1u);
  expect_trade(trades[0], 1, 2, 10'000, 40);
  EXPECT_EQ(book.best_bid(), 10'000);
  EXPECT_EQ(book.volume_at(Side::Buy, 10'000), 60u);
  EXPECT_FALSE(book.best_ask().has_value());
}

TYPED_TEST(Matching, MakerRemainderStaysAfterPartialFill) {
  TypeParam book;
  book.submit(limit(1, Side::Sell, 10'000, 100));
  auto trades = book.submit(limit(2, Side::Buy, 10'000, 30));

  ASSERT_EQ(trades.size(), 1u);
  expect_trade(trades[0], 1, 2, 10'000, 30);
  EXPECT_EQ(book.volume_at(Side::Sell, 10'000), 70u);
  EXPECT_EQ(book.order_count(), 1u);
}

TYPED_TEST(Matching, TimePriorityWithinPriceLevel) {
  TypeParam book;
  book.submit(limit(1, Side::Sell, 10'000, 50));
  book.submit(limit(2, Side::Sell, 10'000, 50));
  auto trades = book.submit(limit(3, Side::Buy, 10'000, 70));

  ASSERT_EQ(trades.size(), 2u);
  expect_trade(trades[0], 1, 3, 10'000, 50);  // earlier order fills first
  expect_trade(trades[1], 2, 3, 10'000, 20);
  EXPECT_EQ(book.volume_at(Side::Sell, 10'000), 30u);
}

TYPED_TEST(Matching, PricePriorityAcrossLevels) {
  TypeParam book;
  book.submit(limit(1, Side::Sell, 10'002, 10));
  book.submit(limit(2, Side::Sell, 10'000, 10));
  book.submit(limit(3, Side::Sell, 10'001, 10));
  auto trades = book.submit(limit(4, Side::Buy, 10'002, 25));

  ASSERT_EQ(trades.size(), 3u);
  expect_trade(trades[0], 2, 4, 10'000, 10);  // best price first
  expect_trade(trades[1], 3, 4, 10'001, 10);
  expect_trade(trades[2], 1, 4, 10'002, 5);
  EXPECT_EQ(book.volume_at(Side::Sell, 10'002), 5u);
}

TYPED_TEST(Matching, LimitOrderNeverTradesThroughItsPrice) {
  TypeParam book;
  book.submit(limit(1, Side::Sell, 10'000, 10));
  book.submit(limit(2, Side::Sell, 10'005, 10));
  auto trades = book.submit(limit(3, Side::Buy, 10'002, 20));

  ASSERT_EQ(trades.size(), 1u);
  expect_trade(trades[0], 1, 3, 10'000, 10);
  EXPECT_EQ(book.best_bid(), 10'002);  // remainder rests at its own limit
  EXPECT_EQ(book.volume_at(Side::Buy, 10'002), 10u);
  EXPECT_EQ(book.best_ask(), 10'005);
}

TYPED_TEST(Matching, SellSideMatchesHighestBidFirst) {
  TypeParam book;
  book.submit(limit(1, Side::Buy, 9'998, 10));
  book.submit(limit(2, Side::Buy, 10'000, 10));
  auto trades = book.submit(limit(3, Side::Sell, 9'998, 15));

  ASSERT_EQ(trades.size(), 2u);
  expect_trade(trades[0], 2, 3, 10'000, 10);
  expect_trade(trades[1], 1, 3, 9'998, 5);
  EXPECT_EQ(book.volume_at(Side::Buy, 9'998), 5u);
}

// ---- Market orders ---------------------------------------------------------

TYPED_TEST(Matching, MarketOrderSweepsLevelsAndNeverRests) {
  TypeParam book;
  book.submit(limit(1, Side::Sell, 10'000, 10));
  book.submit(limit(2, Side::Sell, 10'001, 10));
  auto trades = book.submit(market(3, Side::Buy, 15));

  ASSERT_EQ(trades.size(), 2u);
  expect_trade(trades[0], 1, 3, 10'000, 10);
  expect_trade(trades[1], 2, 3, 10'001, 5);
  EXPECT_FALSE(book.best_bid().has_value());
  EXPECT_EQ(book.order_count(), 1u);
}

TYPED_TEST(Matching, MarketOrderRemainderIsDiscardedWhenLiquidityRunsOut) {
  TypeParam book;
  book.submit(limit(1, Side::Sell, 10'000, 10));
  auto trades = book.submit(market(2, Side::Buy, 50));

  ASSERT_EQ(trades.size(), 1u);
  expect_trade(trades[0], 1, 2, 10'000, 10);
  EXPECT_FALSE(book.best_bid().has_value());
  EXPECT_EQ(book.order_count(), 0u);
}

TYPED_TEST(Matching, MarketOrderOnEmptyBookDoesNothing) {
  TypeParam book;
  auto trades = book.submit(market(1, Side::Sell, 10));

  EXPECT_TRUE(trades.empty());
  EXPECT_EQ(book.order_count(), 0u);
}

// ---- Cancels ---------------------------------------------------------------

TYPED_TEST(Matching, CancelRemovesRestingOrder) {
  TypeParam book;
  book.submit(limit(1, Side::Buy, 10'000, 100));

  EXPECT_TRUE(book.cancel(1));
  EXPECT_EQ(book.order_count(), 0u);
  EXPECT_FALSE(book.best_bid().has_value());
  EXPECT_FALSE(book.cancel(1));  // already gone
}

TYPED_TEST(Matching, CancelPreservesQueueOrderOfOthers) {
  TypeParam book;
  book.submit(limit(1, Side::Buy, 10'000, 10));
  book.submit(limit(2, Side::Buy, 10'000, 10));
  book.submit(limit(3, Side::Buy, 10'000, 10));
  ASSERT_TRUE(book.cancel(2));

  auto trades = book.submit(limit(4, Side::Sell, 10'000, 20));
  ASSERT_EQ(trades.size(), 2u);
  expect_trade(trades[0], 1, 4, 10'000, 10);
  expect_trade(trades[1], 3, 4, 10'000, 10);
}

TYPED_TEST(Matching, CancelPartiallyFilledOrderRemovesRemainder) {
  TypeParam book;
  book.submit(limit(1, Side::Sell, 10'000, 100));
  book.submit(limit(2, Side::Buy, 10'000, 40));

  EXPECT_TRUE(book.cancel(1));
  EXPECT_EQ(book.volume_at(Side::Sell, 10'000), 0u);
  EXPECT_FALSE(book.best_ask().has_value());
}

TYPED_TEST(Matching, CancelReducesLevelVolumeWhenOthersRemain) {
  TypeParam book;
  book.submit(limit(1, Side::Buy, 10'000, 30));
  book.submit(limit(2, Side::Buy, 10'000, 50));
  ASSERT_TRUE(book.cancel(1));

  EXPECT_EQ(book.volume_at(Side::Buy, 10'000), 50u);
  EXPECT_EQ(book.best_bid(), 10'000);
  EXPECT_EQ(book.order_count(), 1u);
}

TYPED_TEST(Matching, FullyFilledOrderCannotBeCancelled) {
  TypeParam book;
  book.submit(limit(1, Side::Sell, 10'000, 10));
  book.submit(limit(2, Side::Buy, 10'000, 10));

  EXPECT_FALSE(book.cancel(1));
}

// ---- Input guards ----------------------------------------------------------

TYPED_TEST(Matching, ZeroQuantityOrderIsIgnored) {
  TypeParam book;
  auto trades = book.submit(limit(1, Side::Buy, 10'000, 0));

  EXPECT_TRUE(trades.empty());
  EXPECT_EQ(book.order_count(), 0u);
  EXPECT_FALSE(book.best_bid().has_value());
}
