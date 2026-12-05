// Order book benchmark: throughput and per-operation latency.
//
//   engine_bench [--ops N] [--runs R] [--impl map|opt|opt-buf|all] [--throughput-only]
//
// Method (see docs/cpp/BENCHMARKS.md):
//  - The order flow is generated once, up front; timing covers the book only.
//  - Each run starts from a fresh book with the same untimed prefill.
//  - Throughput run: one clock read before and after the whole stream.
//  - Latency run: a clock read around every operation; percentiles over all ops.
//  - R runs per implementation; reported values are medians across runs.

#include <algorithm>
#include <chrono>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <string>
#include <vector>

#include "alphaloop/map_order_book.hpp"
#include "alphaloop/order_book.hpp"
#include "order_flow.hpp"

using namespace alphaloop;
using namespace alphaloop::bench;
using Clock = std::chrono::steady_clock;

namespace {

volatile std::uint64_t g_sink = 0;  // keeps results observable to the optimizer

// Default: the vector-returning submit(), available on every book.
template <class Book>
struct ReturnApi {
  Book book;
  std::uint64_t apply(const Op& op) {
    if (op.kind == Op::Kind::Submit) {
      const auto trades = book.submit(op.order);
      std::uint64_t s = trades.size();
      for (const Trade& t : trades) s += t.quantity;
      return s;
    }
    return book.cancel(op.cancel_id) ? 1 : 0;
  }
};

// Buffered: submit(order, trades) into one reused buffer (OrderBook only).
template <class Book>
struct BufferApi {
  Book book;
  std::vector<Trade> trades;
  std::uint64_t apply(const Op& op) {
    if (op.kind == Op::Kind::Submit) {
      book.submit(op.order, trades);
      std::uint64_t s = trades.size();
      for (const Trade& t : trades) s += t.quantity;
      return s;
    }
    return book.cancel(op.cancel_id) ? 1 : 0;
  }
};

template <class Harness>
void prefill(Harness& h, const Flow& flow) {
  for (const Op& op : flow.prefill) g_sink = g_sink + h.apply(op);
}

struct Percentiles {
  double p50, p99, p999, max;
};

Percentiles percentiles(std::vector<std::uint32_t> v) {
  auto at = [&](double q) {
    const std::size_t k = static_cast<std::size_t>(q * (v.size() - 1));
    std::nth_element(v.begin(), v.begin() + k, v.end());
    return static_cast<double>(v[k]);
  };
  return {at(0.50), at(0.99), at(0.999), static_cast<double>(*std::max_element(v.begin(), v.end()))};
}

double median(std::vector<double> v) {
  std::sort(v.begin(), v.end());
  return v[v.size() / 2];
}

struct Result {
  double mops;                      // million operations per second
  Percentiles all, submit, cancel;  // nanoseconds
  std::uint64_t checksum;
};

template <class Harness>
Result run(const Flow& flow, int runs, bool throughput_only) {
  std::vector<double> mops;
  std::vector<Percentiles> all, sub, can;
  std::uint64_t checksum = 0;

  for (int r = 0; r < runs; ++r) {
    {  // throughput
      Harness h;
      prefill(h, flow);
      std::uint64_t sum = 0;
      const auto t0 = Clock::now();
      for (const Op& op : flow.ops) sum += h.apply(op);
      const auto t1 = Clock::now();
      g_sink = g_sink + sum;
      checksum = sum;
      const double sec = std::chrono::duration<double>(t1 - t0).count();
      mops.push_back(flow.ops.size() / sec / 1e6);
    }
    if (!throughput_only) {  // latency
      Harness h;
      prefill(h, flow);
      std::vector<std::uint32_t> lat_all, lat_sub, lat_can;
      lat_all.reserve(flow.ops.size());
      lat_sub.reserve(flow.ops.size());
      lat_can.reserve(flow.ops.size());
      for (const Op& op : flow.ops) {
        const auto t0 = Clock::now();
        g_sink = g_sink + h.apply(op);
        const auto t1 = Clock::now();
        const auto ns = static_cast<std::uint32_t>(
            std::chrono::duration_cast<std::chrono::nanoseconds>(t1 - t0).count());
        lat_all.push_back(ns);
        (op.kind == Op::Kind::Submit ? lat_sub : lat_can).push_back(ns);
      }
      all.push_back(percentiles(std::move(lat_all)));
      sub.push_back(percentiles(std::move(lat_sub)));
      can.push_back(percentiles(std::move(lat_can)));
    }
  }

  auto med = [](const std::vector<Percentiles>& v) {
    std::vector<double> a, b, c, d;
    for (const auto& p : v) { a.push_back(p.p50); b.push_back(p.p99); c.push_back(p.p999); d.push_back(p.max); }
    return Percentiles{median(a), median(b), median(c), median(d)};
  };
  if (throughput_only) return {median(mops), {}, {}, {}, checksum};
  return {median(mops), med(all), med(sub), med(can), checksum};
}

// Smallest and median gap between consecutive clock reads, in ns.
void report_clock() {
  std::vector<std::uint32_t> gaps;
  for (int i = 0; i < 100'000; ++i) {
    const auto a = Clock::now();
    const auto b = Clock::now();
    gaps.push_back(static_cast<std::uint32_t>(
        std::chrono::duration_cast<std::chrono::nanoseconds>(b - a).count()));
  }
  std::sort(gaps.begin(), gaps.end());
  std::uint32_t nonzero = 0;
  for (auto g : gaps) if (g > 0) { nonzero = g; break; }
  std::printf("clock: steady_clock, back-to-back read gap median %u ns, smallest non-zero %u ns\n",
              gaps[gaps.size() / 2], nonzero);
}

void print(const char* name, const Result& r) {
  std::printf("%-13s %8.2f Mops/s | all p50 %5.0f p99 %6.0f p99.9 %7.0f max %8.0f ns"
              " | submit p50 %5.0f p99 %6.0f | cancel p50 %5.0f p99 %6.0f | checksum %llu\n",
              name, r.mops, r.all.p50, r.all.p99, r.all.p999, r.all.max, r.submit.p50,
              r.submit.p99, r.cancel.p50, r.cancel.p99,
              static_cast<unsigned long long>(r.checksum));
}

}  // namespace

int main(int argc, char** argv) {
  FlowConfig cfg;
  int runs = 5;
  std::string impl = "all";
  bool throughput_only = false;
  for (int i = 1; i < argc; ++i) {
    if (!std::strcmp(argv[i], "--ops") && i + 1 < argc) cfg.ops = std::strtoull(argv[++i], nullptr, 10);
    else if (!std::strcmp(argv[i], "--runs") && i + 1 < argc) runs = std::atoi(argv[++i]);
    else if (!std::strcmp(argv[i], "--impl") && i + 1 < argc) impl = argv[++i];
    else if (!std::strcmp(argv[i], "--throughput-only")) throughput_only = true;
    else { std::fprintf(stderr, "usage: %s [--ops N] [--runs R] [--impl map|opt|opt-buf|all] [--throughput-only]\n", argv[0]); return 2; }
  }

  FlowGenerator gen(cfg);
  const Flow flow = gen.generate();
  std::size_t submits = 0;
  for (const Op& op : flow.ops) submits += op.kind == Op::Kind::Submit;
  std::printf("workload: %s, seed %llu, untimed setup %zu, timed ops %zu (submit %.1f%%, cancel %.1f%%), "
              "resting orders min/mean/max %zu/%.0f/%zu, runs %d\n",
              cfg.name.c_str(), static_cast<unsigned long long>(cfg.seed), flow.prefill.size(),
              flow.ops.size(), 100.0 * submits / flow.ops.size(),
              100.0 * (flow.ops.size() - submits) / flow.ops.size(), gen.depth_min(),
              gen.depth_mean(), gen.depth_max(), runs);
  report_clock();
  std::fflush(stdout);  // lets a profiler attach after generation finishes

  std::vector<std::uint64_t> checksums;
  auto report = [&](const char* name, const Result& r) {
    print(name, r);
    checksums.push_back(r.checksum);
  };
  if (impl == "map" || impl == "all")
    report("MapOrderBook", run<ReturnApi<MapOrderBook>>(flow, runs, throughput_only));
  if (impl == "opt" || impl == "all")
    report("OrderBook", run<ReturnApi<OrderBook>>(flow, runs, throughput_only));
  if (impl == "opt-buf" || impl == "opt" || impl == "all")
    report("OrderBook+buf", run<BufferApi<OrderBook>>(flow, runs, throughput_only));

  // Every implementation replays the same flow, so the trades must agree.
  for (std::uint64_t c : checksums) {
    if (c != checksums.front()) {
      std::fprintf(stderr, "error: implementations produced different trade checksums\n");
      return 1;
    }
  }
  return 0;
}
