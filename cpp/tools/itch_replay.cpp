// itch_replay: rebuild every order book of one ITCH day.
//
//   itch_replay <file[.gz]> [--book opt|map] [--window N] [--json out.json]
//               [--symbols AAPL,MSFT,...]
//
// Replays the day's book messages into one book per instrument (itch_replay.hpp)
// with OrderBook (default; --window sets its window in levels) or MapOrderBook.
// Checks, from the feed itself:
//   - every execution, cancel, delete and replace names a live order on its
//     instrument's book and takes no more shares than it has; every new
//     reference is unused;
//   - the replay's running count of live orders equals the orders on all books,
//     at the start of every hour and at the end;
//   - every book is empty at the end of the day.
// Prints aggregates only; --symbols adds each named book's peak order count
// and its state at 16:00, kept local.

#include <sys/resource.h>

#include <algorithm>
#include <chrono>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <fstream>
#include <iostream>
#include <memory>
#include <sstream>
#include <string>
#include <type_traits>
#include <vector>

#include "alphaloop/itch.hpp"
#include "alphaloop/itch_file.hpp"
#include "alphaloop/itch_replay.hpp"
#include "alphaloop/map_order_book.hpp"
#include "alphaloop/order_book.hpp"

namespace itch = alphaloop::itch;
using alphaloop::MapOrderBook;
using alphaloop::OrderBook;
using alphaloop::Side;

namespace {

constexpr std::uint64_t kHour = 3'600'000'000'000ULL;
constexpr std::uint64_t kClose = 16 * kHour;

struct Checkpoint {
  std::uint64_t hour;
  std::uint64_t live_orders;
  std::uint64_t orders_on_books;
};

struct Watched {
  std::string symbol;
  std::uint16_t locate = 0;
  bool found = false;
  std::uint64_t peak_orders = 0;
  std::uint64_t orders_at_close = 0;
  std::string bid_at_close, ask_at_close;
};

std::string dollars(itch::Price4 p) {
  char buf[32];
  std::snprintf(buf, sizeof buf, "%u.%04u", p / 10'000, p % 10'000);
  return buf;
}

std::uint64_t peak_rss_bytes() {
  rusage ru{};
  getrusage(RUSAGE_SELF, &ru);
#ifdef __APPLE__
  return static_cast<std::uint64_t>(ru.ru_maxrss);  // bytes on macOS
#else
  return static_cast<std::uint64_t>(ru.ru_maxrss) * 1024;  // KiB on Linux
#endif
}

template <class Book>
struct Driver {
  itch::Replay<Book> replay;
  std::vector<Checkpoint> checkpoints;
  std::vector<Watched> watched;
  std::vector<std::uint64_t> peak_per_book = std::vector<std::uint64_t>(65'536, 0);
  std::uint64_t next_checkpoint = 0;
  bool closed = false;
  std::uint64_t messages = 0;

  explicit Driver(typename itch::Replay<Book>::MakeBook make) : replay(std::move(make)) {}

  void checkpoint(std::uint64_t hour) {
    checkpoints.push_back({hour, replay.stats().live_orders, replay.orders_on_books()});
  }

  void snapshot_close() {
    for (auto& w : watched) {
      if (!w.found) continue;
      const Book* b = replay.book(w.locate);
      if (b == nullptr) continue;
      w.orders_at_close = b->order_count();
      if (auto p = b->best_bid()) w.bid_at_close = dollars(itch::level_price(*p));
      if (auto p = b->best_ask()) w.ask_at_close = dollars(itch::level_price(*p));
    }
  }

  void before(const itch::Header& h) {
    ++messages;
    while (h.timestamp >= next_checkpoint) {
      if (next_checkpoint > 0) checkpoint(next_checkpoint / kHour);
      next_checkpoint += kHour;
    }
    if (!closed && h.timestamp >= kClose) {
      snapshot_close();
      closed = true;
    }
  }

  template <class T>
  void on(const T& m) {
    before(m.h);
    replay.on(m);
    if constexpr (std::is_same_v<T, itch::AddOrder>) {
      if (const Book* b = replay.book(m.h.locate)) {
        auto& peak = peak_per_book[m.h.locate];
        peak = std::max<std::uint64_t>(peak, b->order_count());
      }
    }
    if constexpr (std::is_same_v<T, itch::StockDirectory>) {
      for (auto& w : watched) {
        if (w.symbol == m.stock.view()) {
          w.locate = m.h.locate;
          w.found = true;
        }
      }
    }
  }
  void on_other(const itch::Header& h) {
    before(h);
    replay.on_other(h);
  }
};

template <class Book>
int run(const std::string& path, typename itch::Replay<Book>::MakeBook make, const char* book_name,
        std::size_t window, const std::vector<std::string>& symbols, const std::string& json_out) {
  auto d = std::make_unique<Driver<Book>>(std::move(make));
  for (const auto& s : symbols) {
    Watched w;
    w.symbol = s;
    d->watched.push_back(w);
  }

  const auto t0 = std::chrono::steady_clock::now();
  itch::StreamParser parser;
  itch::ReadStats rs;
  try {
    rs = itch::read_stream(path, [&](const std::uint8_t* data, std::size_t n) { parser.feed(data, n, *d); });
    parser.finish();
  } catch (const std::exception& e) {
    std::cerr << "itch_replay: " << e.what() << "\n";
    return 2;
  }
  const double secs = std::chrono::duration<double>(std::chrono::steady_clock::now() - t0).count();
  if (!d->closed) d->snapshot_close();
  d->checkpoint(24);  // end of day

  const auto& s = d->replay.stats();
  std::uint64_t books_not_empty = 0, recenters = 0;
  d->replay.for_each_book([&](std::uint16_t, const Book& b) {
    if (b.order_count() != 0) ++books_not_empty;
    if constexpr (std::is_same_v<Book, OrderBook>) recenters += b.recenters();
  });
  std::uint64_t checkpoint_mismatches = 0;
  for (const auto& c : d->checkpoints) checkpoint_mismatches += c.live_orders != c.orders_on_books;
  for (auto& w : d->watched) {
    if (w.found) w.peak_orders = d->peak_per_book[w.locate];
  }
  const std::uint64_t book_messages = s.adds + s.executions + s.executions_at_price + s.cancels +
                                      s.deletes + s.replaces + s.errors();
  const bool ok = s.errors() == 0 && checkpoint_mismatches == 0 && books_not_empty == 0 && s.live_orders == 0;

  const unsigned peak_s = static_cast<unsigned>(s.peak_timestamp / 1'000'000'000ULL);
  char peak_time[16];
  std::snprintf(peak_time, sizeof peak_time, "%02u:%02u:%02u", peak_s / 3600, peak_s / 60 % 60, peak_s % 60);

  std::printf("book: %s", book_name);
  if (window) std::printf(" (window %zu levels)", window);
  std::printf("\nmessages: %llu, book messages: %llu, books: %zu\n", (unsigned long long)d->messages,
              (unsigned long long)book_messages, d->replay.book_count());
  std::printf("applied: add %llu, execute %llu, execute at price %llu, cancel %llu, delete %llu, replace %llu\n",
              (unsigned long long)s.adds, (unsigned long long)s.executions,
              (unsigned long long)s.executions_at_price, (unsigned long long)s.cancels,
              (unsigned long long)s.deletes, (unsigned long long)s.replaces);
  std::printf("shares: executed %llu, cancelled %llu\n", (unsigned long long)s.shares_executed,
              (unsigned long long)s.shares_cancelled);
  std::printf("did not land: add %llu, side %llu, unknown order %llu, short reduce %llu, replace %llu\n",
              (unsigned long long)s.add_rejected, (unsigned long long)s.bad_side,
              (unsigned long long)s.unknown_order, (unsigned long long)s.short_reduce,
              (unsigned long long)s.replace_rejected);
  std::printf("peak live orders: %llu at %s\n", (unsigned long long)s.peak_live_orders, peak_time);
  std::printf("hourly checks: %zu, mismatches %llu; end of day: %llu live, %llu books not empty\n",
              d->checkpoints.size(), (unsigned long long)checkpoint_mismatches,
              (unsigned long long)s.live_orders, (unsigned long long)books_not_empty);
  if constexpr (std::is_same_v<Book, OrderBook>) {
    std::printf("window moves: %llu\n", (unsigned long long)recenters);
  }
  for (const auto& w : d->watched) {
    if (!w.found) {
      std::printf("%s: not in the directory\n", w.symbol.c_str());
      continue;
    }
    std::printf("%s: peak %llu orders; at 16:00 %llu orders, bid %s, ask %s\n", w.symbol.c_str(),
                (unsigned long long)w.peak_orders, (unsigned long long)w.orders_at_close,
                w.bid_at_close.empty() ? "-" : w.bid_at_close.c_str(),
                w.ask_at_close.empty() ? "-" : w.ask_at_close.c_str());
  }
  std::printf("time: %.1f s (%.1f M messages/s, including decompression), peak memory %.0f MB\n", secs,
              d->messages / secs / 1e6, peak_rss_bytes() / 1e6);
  std::printf("result: %s\n", ok ? "consistent" : "NOT CONSISTENT");

  if (!json_out.empty()) {
    std::ostringstream js;
    js << "{\n  \"book\": \"" << book_name << "\",\n  \"window_levels\": " << window
       << ",\n  \"file_bytes\": " << rs.file_bytes << ",\n  \"messages\": " << d->messages
       << ",\n  \"book_messages\": " << book_messages << ",\n  \"books\": " << d->replay.book_count()
       << ",\n  \"applied\": {\"add\": " << s.adds << ", \"execute\": " << s.executions
       << ", \"execute_at_price\": " << s.executions_at_price << ", \"cancel\": " << s.cancels
       << ", \"delete\": " << s.deletes << ", \"replace\": " << s.replaces << "}"
       << ",\n  \"shares_executed\": " << s.shares_executed << ",\n  \"shares_cancelled\": " << s.shares_cancelled
       << ",\n  \"did_not_land\": {\"add\": " << s.add_rejected << ", \"side\": " << s.bad_side
       << ", \"unknown_order\": " << s.unknown_order << ", \"short_reduce\": " << s.short_reduce
       << ", \"replace\": " << s.replace_rejected << "}"
       << ",\n  \"peak_live_orders\": " << s.peak_live_orders << ",\n  \"peak_time\": \"" << peak_time << "\""
       << ",\n  \"hourly_live_orders\": [";
    for (std::size_t i = 0; i < d->checkpoints.size(); ++i) {
      js << (i ? ", " : "") << "[" << d->checkpoints[i].hour << ", " << d->checkpoints[i].live_orders << "]";
    }
    js << "],\n  \"checkpoint_mismatches\": " << checkpoint_mismatches << ",\n  \"books_not_empty\": "
       << books_not_empty << ",\n  \"window_moves\": " << recenters << ",\n  \"seconds\": " << secs
       << ",\n  \"peak_rss_bytes\": " << peak_rss_bytes() << ",\n  \"consistent\": " << (ok ? "true" : "false")
       << "\n}\n";
    std::ofstream(json_out) << js.str();
  }
  return ok ? 0 : 1;
}

}  // namespace

int main(int argc, char** argv) {
  if (argc < 2) {
    std::cerr << "usage: itch_replay <file[.gz]> [--book opt|map] [--window N] [--json out.json]"
                 " [--symbols A,B,...]\n";
    return 2;
  }
  std::string book = "opt", json_out;
  std::size_t window = OrderBook::kDefaultWindowLevels;
  std::vector<std::string> symbols;
  for (int i = 2; i + 1 < argc; i += 2) {
    if (std::strcmp(argv[i], "--book") == 0) {
      book = argv[i + 1];
    } else if (std::strcmp(argv[i], "--window") == 0) {
      char* end = nullptr;
      window = std::strtoul(argv[i + 1], &end, 10);
      if (end == argv[i + 1] || *end != '\0') {
        std::cerr << "itch_replay: --window needs a number of levels\n";
        return 2;
      }
    } else if (std::strcmp(argv[i], "--json") == 0) {
      json_out = argv[i + 1];
    } else if (std::strcmp(argv[i], "--symbols") == 0) {
      std::stringstream ss(argv[i + 1]);
      for (std::string s; std::getline(ss, s, ',');) symbols.push_back(s);
    } else {
      std::cerr << "itch_replay: unknown option " << argv[i] << "\n";
      return 2;
    }
  }
  if (book == "map") {
    return run<MapOrderBook>(argv[1], [] { return std::make_unique<MapOrderBook>(); }, "MapOrderBook", 0,
                             symbols, json_out);
  }
  if (book != "opt") {
    std::cerr << "itch_replay: --book must be opt or map\n";
    return 2;
  }
  try {
    OrderBook probe(window);  // reject a bad window size before reading
  } catch (const std::exception& e) {
    std::cerr << "itch_replay: " << e.what() << "\n";
    return 2;
  }
  return run<OrderBook>(argv[1], [window] { return std::make_unique<OrderBook>(window); }, "OrderBook", window,
                        symbols, json_out);
}
