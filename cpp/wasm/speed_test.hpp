#pragma once

// In-browser speed test: the benchmark's order flow (bench/order_flow.hpp),
// run through the std::map baseline and the optimized book, timed the same
// way as engine_bench's throughput run (one clock read before and after the
// stream, generation and prefill untimed).
//
// The numbers depend on the visitor's machine and browser, and WebAssembly
// is slower than native code; the page labels them as such. The useful
// comparison is the ratio between the two books on the same machine.

#include <chrono>
#include <cstdint>
#include <type_traits>
#include <vector>

#include "alphaloop/map_order_book.hpp"
#include "alphaloop/order_book.hpp"
#include "order_flow.hpp"

namespace alphaloop::demo {

struct SpeedRun {
  double seconds = 0;
  double mops = 0;
  std::uint64_t checksum = 0;  // trades and filled quantity; equal for both books
};

struct SpeedResult {
  std::size_t ops = 0;
  double depth_mean = 0;  // resting orders during the timed stream
  SpeedRun baseline;      // MapOrderBook
  SpeedRun optimized;     // OrderBook, buffered submit
};

namespace detail {

template <class Book>
std::uint64_t apply(Book& book, const bench::Op& op, std::vector<Trade>& trades) {
  if (op.kind == bench::Op::Kind::Cancel) return book.cancel(op.cancel_id) ? 1 : 0;
  if constexpr (std::is_same_v<Book, OrderBook>) {
    book.submit(op.order, trades);
  } else {
    trades = book.submit(op.order);
  }
  std::uint64_t s = trades.size();
  for (const Trade& t : trades) s += t.quantity;
  return s;
}

template <class Book>
SpeedRun time_book(const bench::Flow& flow) {
  using Clock = std::chrono::steady_clock;
  Book book;
  std::vector<Trade> trades;
  for (const auto& op : flow.prefill) apply(book, op, trades);
  std::uint64_t sum = 0;
  const auto t0 = Clock::now();
  for (const auto& op : flow.ops) sum += apply(book, op, trades);
  const auto t1 = Clock::now();
  SpeedRun r;
  r.seconds = std::chrono::duration<double>(t1 - t0).count();
  r.mops = r.seconds > 0 ? flow.ops.size() / r.seconds / 1e6 : 0;
  r.checksum = sum;
  return r;
}

}  // namespace detail

inline SpeedResult speed_test(std::size_t ops, std::uint64_t seed) {
  bench::FlowConfig cfg;  // engine_bench's defaults: same prefill and warm-up
  cfg.seed = seed;
  cfg.ops = ops;
  bench::FlowGenerator gen(cfg);
  const bench::Flow flow = gen.generate();

  SpeedResult r;
  r.ops = flow.ops.size();
  r.depth_mean = gen.depth_mean();
  r.baseline = detail::time_book<MapOrderBook>(flow);
  r.optimized = detail::time_book<OrderBook>(flow);
  return r;
}

}  // namespace alphaloop::demo
