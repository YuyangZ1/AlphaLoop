// itch_bench: time the order books alone on a real ITCH day.
//
//   itch_bench <file[.gz]> [--book opt|map] [--window N] [--latency]
//              [--chunk EVENTS] [--json out.json]
//
// Method (see docs/cpp/BENCHMARKS.md):
//  - The day is read and decoded in chunks of book messages (A F E C X D U),
//    untimed, into memory; each chunk is then applied to the books through
//    itch::Replay, the replay of step 4, and only that is timed. Reading,
//    decompressing and decoding the 4.8 GB file never enter the figures.
//  - Throughput: one clock read before and after each chunk; the day's figure
//    is the sum over chunks.
//  - --latency: a clock read around every message instead; percentiles by
//    message type, from a 1 ns histogram. The clock reads add their own cost,
//    so throughput is taken from runs without --latency.
//  - The replay's checks still run: every message must land and every book
//    must be empty at the end, or the run is reported as inconsistent.

#include <sys/resource.h>

#include <algorithm>
#include <array>
#include <chrono>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <fstream>
#include <iostream>
#include <memory>
#include <sstream>
#include <string>
#include <type_traits>
#include <variant>
#include <vector>

#include "alphaloop/itch.hpp"
#include "alphaloop/itch_file.hpp"
#include "alphaloop/itch_replay.hpp"
#include "alphaloop/map_order_book.hpp"
#include "alphaloop/order_book.hpp"

namespace itch = alphaloop::itch;
using alphaloop::MapOrderBook;
using alphaloop::OrderBook;
using Clock = std::chrono::steady_clock;

namespace {

using Event = std::variant<itch::AddOrder, itch::OrderExecuted, itch::OrderExecutedWithPrice, itch::OrderCancel,
                           itch::OrderDelete, itch::OrderReplace>;
constexpr std::size_t kKinds = std::variant_size_v<Event>;
const char* kKindNames[kKinds] = {"add", "execute", "execute at price", "cancel", "delete", "replace"};

// Collects the book messages of a chunk; everything else is skipped.
struct Collector {
  std::vector<Event>* out;
  void on(const itch::AddOrder& m) { out->emplace_back(m); }
  void on(const itch::OrderExecuted& m) { out->emplace_back(m); }
  void on(const itch::OrderExecutedWithPrice& m) { out->emplace_back(m); }
  void on(const itch::OrderCancel& m) { out->emplace_back(m); }
  void on(const itch::OrderDelete& m) { out->emplace_back(m); }
  void on(const itch::OrderReplace& m) { out->emplace_back(m); }
  template <class T>
  void on(const T&) {}
  void on_other(const itch::Header&) {}
};

// Latency histogram: 1 ns buckets up to 1 ms, then one overflow bucket.
constexpr std::size_t kBuckets = 1'000'001;
struct Histogram {
  std::vector<std::uint64_t> n = std::vector<std::uint64_t>(kBuckets, 0);
  std::uint64_t count = 0;
  std::uint64_t max = 0;
  void add(std::uint64_t ns) {
    ++n[std::min<std::uint64_t>(ns, kBuckets - 1)];
    ++count;
    max = std::max(max, ns);
  }
  double at(double q) const {
    if (count == 0) return 0;
    const auto target = static_cast<std::uint64_t>(q * static_cast<double>(count - 1));
    std::uint64_t seen = 0;
    for (std::size_t i = 0; i < kBuckets; ++i) {
      seen += n[i];
      if (seen > target) return static_cast<double>(i);
    }
    return static_cast<double>(kBuckets - 1);
  }
};

std::uint64_t peak_rss_bytes() {
  rusage ru{};
  getrusage(RUSAGE_SELF, &ru);
#ifdef __APPLE__
  return static_cast<std::uint64_t>(ru.ru_maxrss);
#else
  return static_cast<std::uint64_t>(ru.ru_maxrss) * 1024;
#endif
}

template <class Book>
int run(const std::string& path, typename itch::Replay<Book>::MakeBook make, const std::string& name,
        std::size_t window, bool latency, std::size_t chunk, const std::string& json_out) {
  auto replay = std::make_unique<itch::Replay<Book>>(std::move(make));
  std::vector<Event> events;
  events.reserve(chunk + 64);
  Collector collector{&events};
  std::array<std::uint64_t, kKinds> per_kind{};
  std::vector<Histogram> hist(latency ? kKinds : 0);
  std::uint64_t applied = 0;
  std::uint64_t book_ns = 0;
  std::uint64_t chunks = 0;

  auto apply = [&](const Event& e) { std::visit([&](const auto& m) { replay->on(m); }, e); };
  auto flush = [&]() {
    if (events.empty()) return;
    ++chunks;
    for (const Event& e : events) ++per_kind[e.index()];
    if (latency) {
      for (const Event& e : events) {
        const auto t0 = Clock::now();
        apply(e);
        const auto t1 = Clock::now();
        const auto ns = static_cast<std::uint64_t>(std::chrono::duration_cast<std::chrono::nanoseconds>(t1 - t0).count());
        hist[e.index()].add(ns);
        book_ns += ns;
      }
    } else {
      const auto t0 = Clock::now();
      for (const Event& e : events) apply(e);
      const auto t1 = Clock::now();
      book_ns += static_cast<std::uint64_t>(std::chrono::duration_cast<std::chrono::nanoseconds>(t1 - t0).count());
    }
    applied += events.size();
    events.clear();
  };

  const auto wall0 = Clock::now();
  itch::StreamParser parser;
  try {
    itch::read_stream(path, [&](const std::uint8_t* data, std::size_t n) {
      parser.feed(data, n, collector);
      if (events.size() >= chunk) flush();
    });
    parser.finish();
    flush();
  } catch (const std::exception& e) {
    std::cerr << "itch_bench: " << e.what() << "\n";
    return 2;
  }
  const double wall = std::chrono::duration<double>(Clock::now() - wall0).count();

  const auto& s = replay->stats();
  std::uint64_t books_not_empty = 0, moves = 0;
  replay->for_each_book([&](std::uint16_t, const Book& b) {
    if (b.order_count() != 0) ++books_not_empty;
    if constexpr (std::is_same_v<Book, OrderBook>) moves += b.recenters();
  });
  const bool ok = s.errors() == 0 && s.live_orders == 0 && books_not_empty == 0;
  const double book_s = static_cast<double>(book_ns) / 1e9;
  const double meps = static_cast<double>(applied) / book_s / 1e6;

  std::printf("book: %s", name.c_str());
  if (window) std::printf(" (window %zu)", window);
  std::printf("%s\n", latency ? ", latency run" : "");
  std::printf("events: %llu in %llu chunks; books: %zu; window moves: %llu\n", (unsigned long long)applied,
              (unsigned long long)chunks, replay->book_count(), (unsigned long long)moves);
  std::printf("books alone: %.2f s, %.2f M events/s, %.1f ns per event; whole run %.1f s\n", book_s, meps,
              static_cast<double>(book_ns) / static_cast<double>(applied), wall);
  if (latency) {
    std::printf("latency (ns)        count        p50    p90    p99  p99.9  p99.99      max\n");
    for (std::size_t k = 0; k < kKinds; ++k) {
      const Histogram& h = hist[k];
      std::printf("  %-16s %11llu %7.0f %6.0f %6.0f %6.0f %7.0f %8llu\n", kKindNames[k], (unsigned long long)h.count,
                  h.at(0.50), h.at(0.90), h.at(0.99), h.at(0.999), h.at(0.9999), (unsigned long long)h.max);
    }
  }
  std::printf("peak memory %.0f MB (including a %.0f MB event buffer)\n", peak_rss_bytes() / 1e6,
              static_cast<double>(events.capacity() * sizeof(Event)) / 1e6);
  std::printf("result: %s\n", ok ? "consistent" : "NOT CONSISTENT");

  if (!json_out.empty()) {
    std::ostringstream js;
    js << "{\n  \"book\": \"" << name << "\",\n  \"window_levels\": " << window << ",\n  \"latency_run\": "
       << (latency ? "true" : "false") << ",\n  \"events\": " << applied << ",\n  \"per_kind\": {";
    for (std::size_t k = 0; k < kKinds; ++k) js << (k ? ", " : "") << "\"" << kKindNames[k] << "\": " << per_kind[k];
    js << "},\n  \"book_seconds\": " << book_s << ",\n  \"m_events_per_s\": " << meps
       << ",\n  \"window_moves\": " << moves << ",\n  \"wall_seconds\": " << wall
       << ",\n  \"peak_rss_bytes\": " << peak_rss_bytes();
    if (latency) {
      js << ",\n  \"latency_ns\": {";
      for (std::size_t k = 0; k < kKinds; ++k) {
        const Histogram& h = hist[k];
        js << (k ? ", " : "") << "\"" << kKindNames[k] << "\": {\"p50\": " << h.at(0.5) << ", \"p90\": " << h.at(0.9)
           << ", \"p99\": " << h.at(0.99) << ", \"p999\": " << h.at(0.999) << ", \"p9999\": " << h.at(0.9999)
           << ", \"max\": " << h.max << "}";
      }
      js << "}";
    }
    js << ",\n  \"consistent\": " << (ok ? "true" : "false") << "\n}\n";
    std::ofstream(json_out) << js.str();
  }
  return ok ? 0 : 1;
}

}  // namespace

int main(int argc, char** argv) {
  if (argc < 2) {
    std::cerr << "usage: itch_bench <file[.gz]> [--book opt|map] [--window N] [--latency] [--chunk EVENTS]"
                 " [--json out.json]\n";
    return 2;
  }
  std::string book = "opt", json_out;
  std::size_t window = OrderBook::kDefaultWindowLevels;
  std::size_t chunk = 2'000'000;
  bool latency = false;
  auto number = [](const char* s, std::size_t& out) {
    char* end = nullptr;
    out = std::strtoul(s, &end, 10);
    return end != s && *end == '\0';
  };
  for (int i = 2; i < argc; ++i) {
    if (std::strcmp(argv[i], "--latency") == 0) {
      latency = true;
    } else if (std::strcmp(argv[i], "--book") == 0 && i + 1 < argc) {
      book = argv[++i];
    } else if (std::strcmp(argv[i], "--window") == 0 && i + 1 < argc) {
      if (!number(argv[++i], window)) {
        std::cerr << "itch_bench: --window needs a number of levels\n";
        return 2;
      }
    } else if (std::strcmp(argv[i], "--chunk") == 0 && i + 1 < argc) {
      if (!number(argv[++i], chunk) || chunk == 0) {
        std::cerr << "itch_bench: --chunk needs a positive number of events\n";
        return 2;
      }
    } else if (std::strcmp(argv[i], "--json") == 0 && i + 1 < argc) {
      json_out = argv[++i];
    } else {
      std::cerr << "itch_bench: unknown option " << argv[i] << "\n";
      return 2;
    }
  }
  if (book == "map") {
    return run<MapOrderBook>(argv[1], [] { return std::make_unique<MapOrderBook>(); }, "MapOrderBook", 0, latency,
                             chunk, json_out);
  }
  if (book != "opt") {
    std::cerr << "itch_bench: --book must be opt or map\n";
    return 2;
  }
  try {
    OrderBook probe(window);
  } catch (const std::exception& e) {
    std::cerr << "itch_bench: " << e.what() << "\n";
    return 2;
  }
  return run<OrderBook>(argv[1], [window] { return std::make_unique<OrderBook>(window); }, "OrderBook", window,
                        latency, chunk, json_out);
}
