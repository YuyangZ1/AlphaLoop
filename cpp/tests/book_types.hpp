#pragma once

// Every order book implementation must pass the same tests. Add a new
// implementation here and all typed suites run against it.

#include <gtest/gtest.h>

#include <string>
#include <type_traits>

#include "alphaloop/map_order_book.hpp"
#include "alphaloop/order_book.hpp"

namespace alphaloop::testing {

using BookTypes = ::testing::Types<MapOrderBook, OrderBook>;

struct BookName {
  template <class T>
  static std::string GetName(int) {
    if (std::is_same_v<T, MapOrderBook>) return "MapOrderBook";
    if (std::is_same_v<T, OrderBook>) return "OrderBook";
    return "Unknown";
  }
};

}  // namespace alphaloop::testing
