#pragma once

#include <cstdint>

namespace alphaloop {

// Prices are stored as integer ticks (e.g. 1 tick = $0.01), never as
// floating point, so that price comparison and level lookup are exact.
using Price = std::int64_t;
using Quantity = std::uint64_t;
using OrderId = std::uint64_t;

enum class Side : std::uint8_t { Buy, Sell };

enum class OrderType : std::uint8_t {
  Limit,   // rests on the book if not fully filled
  Market,  // fills against available liquidity; never rests
};

struct Order {
  OrderId id;
  Side side;
  OrderType type;
  Price price;  // ignored for market orders
  Quantity quantity;
};

// One fill between a resting order (maker) and an incoming order (taker).
// Trades always execute at the maker's price.
struct Trade {
  OrderId maker_id;
  OrderId taker_id;
  Price price;
  Quantity quantity;
};

}  // namespace alphaloop
