// OrderBook's buffered submit(order, trades) must behave exactly like the
// vector-returning submit(order), including clearing a reused buffer.

#include <gtest/gtest.h>

#include <random>
#include <vector>

#include "alphaloop/order_book.hpp"

using namespace alphaloop;

TEST(OrderBookApi, BufferedSubmitClearsReusedBuffer) {
  OrderBook book;
  std::vector<Trade> buf{Trade{99, 99, 1, 1}};  // stale content
  book.submit(Order{1, Side::Sell, OrderType::Limit, 100, 10}, buf);
  EXPECT_TRUE(buf.empty());
  book.submit(Order{2, Side::Buy, OrderType::Limit, 100, 4}, buf);
  ASSERT_EQ(buf.size(), 1u);
  EXPECT_EQ(buf[0].maker_id, 1u);
  EXPECT_EQ(buf[0].quantity, 4u);
}

TEST(OrderBookApi, BufferedAndReturningSubmitAgree) {
  std::mt19937_64 rng(5);
  OrderBook a, b;
  std::vector<Trade> buf;
  for (OrderId id = 1; id <= 200'000; ++id) {
    const bool cancel = rng() % 3 == 0;
    if (cancel) {
      const OrderId target = 1 + rng() % id;
      ASSERT_EQ(a.cancel(target), b.cancel(target));
      continue;
    }
    const bool market = rng() % 10 == 0;
    const Order o{id, rng() % 2 ? Side::Buy : Side::Sell,
                  market ? OrderType::Market : OrderType::Limit,
                  market ? 0 : static_cast<Price>(9'990 + rng() % 21),
                  static_cast<Quantity>(1 + rng() % 100)};
    const auto want = a.submit(o);
    b.submit(o, buf);
    ASSERT_EQ(buf.size(), want.size()) << "order " << id;
    for (std::size_t i = 0; i < want.size(); ++i) {
      ASSERT_EQ(buf[i].maker_id, want[i].maker_id);
      ASSERT_EQ(buf[i].taker_id, want[i].taker_id);
      ASSERT_EQ(buf[i].price, want[i].price);
      ASSERT_EQ(buf[i].quantity, want[i].quantity);
    }
  }
  EXPECT_EQ(a.order_count(), b.order_count());
  EXPECT_EQ(a.best_bid(), b.best_bid());
  EXPECT_EQ(a.best_ask(), b.best_ask());
}
