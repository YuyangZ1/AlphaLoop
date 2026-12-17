// The feed-event operations (add, reduce, cancel, replace): one hand-written
// case per rule, run on every book implementation.

#include <gtest/gtest.h>

#include <tuple>
#include <vector>

#include "book_types.hpp"

using namespace alphaloop;

namespace {
Order market(OrderId id, Side side, Quantity qty) { return Order{id, side, OrderType::Market, 0, qty}; }
}  // namespace

template <class Book>
class FeedEvents : public ::testing::Test {};
TYPED_TEST_SUITE(FeedEvents, alphaloop::testing::BookTypes, alphaloop::testing::BookName);

TYPED_TEST(FeedEvents, AddRestsWithoutMatchingEvenWhenCrossed) {
  TypeParam book;
  EXPECT_TRUE(book.add(1, Side::Sell, 100, 10));
  EXPECT_TRUE(book.add(2, Side::Buy, 105, 7));  // crosses the ask: a feed may report it
  EXPECT_EQ(book.order_count(), 2u);
  EXPECT_EQ(book.best_bid(), 105);
  EXPECT_EQ(book.best_ask(), 100);
  EXPECT_EQ(book.volume_at(Side::Sell, 100), 10u);
  EXPECT_EQ(book.volume_at(Side::Buy, 105), 7u);
}

TYPED_TEST(FeedEvents, AddRejectsDuplicateIdsAndZeroQuantity) {
  TypeParam book;
  EXPECT_TRUE(book.add(1, Side::Buy, 100, 10));
  EXPECT_FALSE(book.add(1, Side::Sell, 200, 5));  // id already on the book
  EXPECT_FALSE(book.add(2, Side::Buy, 100, 0));
  EXPECT_EQ(book.order_count(), 1u);
  EXPECT_EQ(book.volume_at(Side::Buy, 100), 10u);
  EXPECT_FALSE(book.best_ask().has_value());
}

TYPED_TEST(FeedEvents, AddQueuesBehindOrdersAtTheSamePrice) {
  TypeParam book;
  book.add(1, Side::Sell, 100, 5);
  book.add(2, Side::Sell, 100, 5);
  const auto trades = book.submit(market(3, Side::Buy, 7));
  ASSERT_EQ(trades.size(), 2u);
  EXPECT_EQ(trades[0].maker_id, 1u);
  EXPECT_EQ(trades[0].quantity, 5u);
  EXPECT_EQ(trades[1].maker_id, 2u);
  EXPECT_EQ(trades[1].quantity, 2u);
}

TYPED_TEST(FeedEvents, ReduceKeepsTimePriority) {
  TypeParam book;
  book.add(1, Side::Buy, 100, 10);
  book.add(2, Side::Buy, 100, 10);
  EXPECT_EQ(book.reduce(1, 4), 4u);  // a partial execution or cancel
  EXPECT_EQ(book.volume_at(Side::Buy, 100), 16u);
  const auto trades = book.submit(market(3, Side::Sell, 6));
  ASSERT_EQ(trades.size(), 1u);
  EXPECT_EQ(trades[0].maker_id, 1u);  // still first in the queue
  EXPECT_EQ(trades[0].quantity, 6u);
  EXPECT_EQ(book.order_count(), 1u);
}

TYPED_TEST(FeedEvents, ReduceToZeroRemovesTheOrder) {
  TypeParam book;
  book.add(1, Side::Sell, 100, 10);
  book.add(2, Side::Sell, 101, 10);
  EXPECT_EQ(book.reduce(1, 10), 10u);
  EXPECT_EQ(book.order_count(), 1u);
  EXPECT_EQ(book.best_ask(), 101);
  EXPECT_EQ(book.volume_at(Side::Sell, 100), 0u);
  EXPECT_FALSE(book.cancel(1));
}

TYPED_TEST(FeedEvents, ReduceTakesNoMoreThanIsLeft) {
  TypeParam book;
  book.add(1, Side::Buy, 100, 10);
  EXPECT_EQ(book.reduce(1, 25), 10u);  // the caller sees the shortfall
  EXPECT_EQ(book.order_count(), 0u);
  EXPECT_FALSE(book.best_bid().has_value());
}

TYPED_TEST(FeedEvents, ReduceUnknownOrderTakesNothing) {
  TypeParam book;
  book.add(1, Side::Buy, 100, 10);
  EXPECT_EQ(book.reduce(9, 5), 0u);
  EXPECT_EQ(book.reduce(1, 0), 0u);
  EXPECT_EQ(book.volume_at(Side::Buy, 100), 10u);
}

TYPED_TEST(FeedEvents, ReplaceMovesTheOrderAndLosesPriority) {
  TypeParam book;
  book.add(1, Side::Sell, 100, 10);
  book.add(2, Side::Sell, 101, 10);
  EXPECT_TRUE(book.replace(1, 3, 101, 4));  // same side, new price, new id
  EXPECT_EQ(book.order_count(), 2u);
  EXPECT_EQ(book.best_ask(), 101);
  EXPECT_EQ(book.volume_at(Side::Sell, 100), 0u);
  EXPECT_EQ(book.volume_at(Side::Sell, 101), 14u);
  EXPECT_FALSE(book.cancel(1));
  // Order 3 joined the back of the 101 level, behind order 2.
  const auto trades = book.submit(market(4, Side::Buy, 12));
  ASSERT_EQ(trades.size(), 2u);
  EXPECT_EQ(trades[0].maker_id, 2u);
  EXPECT_EQ(trades[1].maker_id, 3u);
  EXPECT_EQ(trades[1].quantity, 2u);
}

TYPED_TEST(FeedEvents, ReplaceAtTheSamePriceAlsoLosesPriority) {
  TypeParam book;
  book.add(1, Side::Buy, 100, 10);
  book.add(2, Side::Buy, 100, 10);
  EXPECT_TRUE(book.replace(1, 3, 100, 10));
  const auto trades = book.submit(market(4, Side::Sell, 5));
  ASSERT_EQ(trades.size(), 1u);
  EXPECT_EQ(trades[0].maker_id, 2u);
}

TYPED_TEST(FeedEvents, ReplaceKeepsTheSide) {
  TypeParam book;
  book.add(1, Side::Buy, 100, 10);
  EXPECT_TRUE(book.replace(1, 2, 200, 10));  // above any ask: still a bid
  EXPECT_EQ(book.best_bid(), 200);
  EXPECT_FALSE(book.best_ask().has_value());
}

TYPED_TEST(FeedEvents, ReplaceRejectsBadInputWithoutChanges) {
  TypeParam book;
  book.add(1, Side::Buy, 100, 10);
  book.add(2, Side::Buy, 99, 10);
  EXPECT_FALSE(book.replace(9, 3, 100, 5));   // unknown old id
  EXPECT_FALSE(book.replace(1, 2, 101, 5));   // new id already on the book
  EXPECT_FALSE(book.replace(1, 3, 101, 0));   // zero quantity
  EXPECT_EQ(book.order_count(), 2u);
  EXPECT_EQ(book.best_bid(), 100);
  EXPECT_EQ(book.volume_at(Side::Buy, 100), 10u);
  EXPECT_TRUE(book.replace(1, 1, 101, 5));    // reusing its own id is allowed
  EXPECT_EQ(book.best_bid(), 101);
}

TYPED_TEST(FeedEvents, DepthIsBestFirstPerSide) {
  TypeParam book;
  for (auto [id, side, price, qty] : std::vector<std::tuple<OrderId, Side, Price, Quantity>>{
           {1, Side::Buy, 99, 1}, {2, Side::Buy, 101, 2}, {3, Side::Buy, 100, 3}, {4, Side::Buy, 101, 4},
           {5, Side::Sell, 105, 5}, {6, Side::Sell, 103, 6}}) {
    book.add(id, side, price, qty);
  }
  using L = std::vector<std::pair<Price, Quantity>>;
  EXPECT_EQ(book.depth(Side::Buy, 10), (L{{101, 6}, {100, 3}, {99, 1}}));
  EXPECT_EQ(book.depth(Side::Sell, 10), (L{{103, 6}, {105, 5}}));
  EXPECT_EQ(book.depth(Side::Buy, 2), (L{{101, 6}, {100, 3}}));
}
