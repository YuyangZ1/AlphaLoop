// Tests specific to OrderBook's tick-indexed price window (D-009).

#include <gtest/gtest.h>

#include <stdexcept>

#include "alphaloop/order_book.hpp"

using namespace alphaloop;

namespace {
Order limit(OrderId id, Side side, Price price, Quantity qty) {
  return Order{id, side, OrderType::Limit, price, qty};
}
}  // namespace

TEST(OrderBookWindow, GrowsUpAndDownAcrossDistantPrices) {
  OrderBook book;
  book.submit(limit(1, Side::Buy, 10'000, 10));
  book.submit(limit(2, Side::Buy, 60'000, 20));   // far above the initial window
  book.submit(limit(3, Side::Buy, -40'000, 30));  // far below it

  EXPECT_EQ(book.best_bid(), 60'000);
  EXPECT_EQ(book.volume_at(Side::Buy, 10'000), 10u);
  EXPECT_EQ(book.volume_at(Side::Buy, 60'000), 20u);
  EXPECT_EQ(book.volume_at(Side::Buy, -40'000), 30u);

  // Sweep through the grown window and check best-price tracking on the way.
  auto trades = book.submit(Order{4, Side::Sell, OrderType::Market, 0, 25});
  ASSERT_EQ(trades.size(), 2u);
  EXPECT_EQ(trades[0].price, 60'000);
  EXPECT_EQ(trades[1].price, 10'000);
  EXPECT_EQ(book.best_bid(), 10'000);
  EXPECT_TRUE(book.cancel(1));
  EXPECT_EQ(book.best_bid(), -40'000);
}

TEST(OrderBookWindow, CancelKeepsBestPriceCorrectAfterGrowth) {
  OrderBook book;
  book.submit(limit(1, Side::Sell, 100, 10));
  book.submit(limit(2, Side::Sell, 90'000, 10));
  EXPECT_TRUE(book.cancel(1));
  EXPECT_EQ(book.best_ask(), 90'000);
  EXPECT_EQ(book.volume_at(Side::Sell, 100), 0u);
}

TEST(OrderBookWindow, ThrowsWhenRestingPricesExceedMaxWindow) {
  OrderBook book;
  book.submit(limit(1, Side::Buy, 0, 10));
  const Price too_far = static_cast<Price>(OrderBook::kMaxWindowTicks) + 1;
  EXPECT_THROW(book.submit(limit(2, Side::Buy, too_far, 10)), std::length_error);
  EXPECT_EQ(book.order_count(), 1u);  // book unchanged
  EXPECT_EQ(book.best_bid(), 0);
}

TEST(OrderBookWindow, VolumeOutsideWindowIsZero) {
  OrderBook book;
  EXPECT_EQ(book.volume_at(Side::Buy, 123), 0u);  // no window yet
  book.submit(limit(1, Side::Buy, 10'000, 10));
  EXPECT_EQ(book.volume_at(Side::Buy, 10'000'000), 0u);
}
