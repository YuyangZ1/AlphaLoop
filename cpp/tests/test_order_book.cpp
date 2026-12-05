#include <gtest/gtest.h>

#include "alphaloop/order_book.hpp"

using namespace alphaloop;

TEST(OrderBook, EmptyBookHasNoQuotes) {
  OrderBook book;
  EXPECT_FALSE(book.best_bid().has_value());
  EXPECT_FALSE(book.best_ask().has_value());
  EXPECT_EQ(book.order_count(), 0u);
  EXPECT_EQ(book.volume_at(Side::Buy, 10'000), 0u);
}

TEST(OrderBook, CancelUnknownIdReturnsFalse) {
  OrderBook book;
  EXPECT_FALSE(book.cancel(42));
}
