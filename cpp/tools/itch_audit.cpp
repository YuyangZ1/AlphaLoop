// itch_audit: check the rebuilt books of one ITCH day against the exchange.
//
//   itch_audit <file[.gz]> [--window N] [--no-shadow] [--json out.json]
//
// Replays the day with OrderBook through itch::Audit (itch_audit.hpp):
//   - for every execution, where the executed order stood in the rebuilt book:
//     first in the queue at its side's best price (price-time priority), behind
//     other orders at the best, or below the best; by session;
//   - crossed and locked touches, counted and timed, by session.
// Unless --no-shadow, MapOrderBook replays the same day alongside, and at the
// start of every hour and at the end every book's full depth on both sides
// must be equal in the two.
// Prints aggregates; the first exceptions are listed by symbol and time, kept
// local.

#include <algorithm>
#include <chrono>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <fstream>
#include <iostream>
#include <limits>
#include <memory>
#include <sstream>
#include <string>
#include <vector>

#include "alphaloop/itch.hpp"
#include "alphaloop/itch_audit.hpp"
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

std::string clock_time(std::uint64_t ns) {
  const std::uint64_t ms = ns / 1'000'000;
  char buf[32];
  std::snprintf(buf, sizeof buf, "%02llu:%02llu:%02llu.%03llu", (unsigned long long)(ms / 3'600'000),
                (unsigned long long)(ms / 60'000 % 60), (unsigned long long)(ms / 1000 % 60),
                (unsigned long long)(ms % 1000));
  return buf;
}

std::string dollars(alphaloop::Price level) {
  const std::uint32_t p = itch::level_price(level);
  char buf[32];
  std::snprintf(buf, sizeof buf, "%u.%04u", p / 10'000, p % 10'000);
  return buf;
}

struct Driver {
  itch::Audit<OrderBook> audit;
  std::unique_ptr<itch::Replay<MapOrderBook>> shadow;
  std::uint64_t next_checkpoint = 0;
  std::uint64_t checkpoints = 0;
  std::uint64_t books_compared = 0;
  std::uint64_t books_different = 0;

  Driver(std::size_t window, bool with_shadow, itch::ReplacePriority rp, std::size_t keep)
      : audit([window] { return std::make_unique<OrderBook>(window); }, keep, rp) {
    if (with_shadow) {
      shadow = std::make_unique<itch::Replay<MapOrderBook>>([] { return std::make_unique<MapOrderBook>(); }, rp);
    }
  }

  void compare() {
    ++checkpoints;
    if (!shadow) return;
    const auto all = std::numeric_limits<std::size_t>::max();
    for (std::uint32_t loc = 0; loc < 65'536; ++loc) {
      const OrderBook* a = audit.replay().book(static_cast<std::uint16_t>(loc));
      const MapOrderBook* b = shadow->book(static_cast<std::uint16_t>(loc));
      if (a == nullptr && b == nullptr) continue;
      ++books_compared;
      const bool same = a != nullptr && b != nullptr && a->order_count() == b->order_count() &&
                        a->depth(Side::Buy, all) == b->depth(Side::Buy, all) &&
                        a->depth(Side::Sell, all) == b->depth(Side::Sell, all);
      if (!same) ++books_different;
    }
  }

  void before(const itch::Header& h) {
    while (h.timestamp >= next_checkpoint) {
      if (next_checkpoint > 0) compare();
      next_checkpoint += kHour;
    }
  }
  template <class T>
  void on(const T& m) {
    before(m.h);
    audit.on(m);
    if (shadow) shadow->on(m);
  }
  void on_other(const itch::Header& h) {
    before(h);
    audit.on_other(h);
    if (shadow) shadow->on_other(h);
  }
};

void print_places(const char* what, const std::array<itch::ExecutionPlaces, itch::kSessions>& by_session) {
  std::printf("%s\n", what);
  for (std::size_t s = 0; s < itch::kSessions; ++s) {
    const auto& p = by_session[s];
    if (p.total() == 0) continue;
    std::printf("  %-13s %11llu: first at best %11llu (%.4f%%), behind at best %llu, below best %llu\n",
                itch::session_name(s), (unsigned long long)p.total(), (unsigned long long)p.first_at_best,
                100.0 * p.first_at_best / p.total(), (unsigned long long)p.behind_at_best,
                (unsigned long long)p.below_best);
    if (p.behind_at_best) {
      std::printf("      orders ahead 1 / 2-10 / 11-100 / more: %llu / %llu / %llu / %llu\n",
                  (unsigned long long)p.ahead[0], (unsigned long long)p.ahead[1], (unsigned long long)p.ahead[2],
                  (unsigned long long)p.ahead[3]);
    }
    if (p.below_best) {
      std::printf("      levels below 1 / 2-10 / 11-100 / more: %llu / %llu / %llu / %llu\n",
                  (unsigned long long)p.levels_away[0], (unsigned long long)p.levels_away[1],
                  (unsigned long long)p.levels_away[2], (unsigned long long)p.levels_away[3]);
    }
  }
}

void json_places(std::ostringstream& js, const char* key,
                 const std::array<itch::ExecutionPlaces, itch::kSessions>& by_session) {
  js << "  \"" << key << "\": {";
  for (std::size_t s = 0; s < itch::kSessions; ++s) {
    const auto& p = by_session[s];
    js << (s ? ", " : "") << "\"" << itch::session_name(s) << "\": {\"first_at_best\": " << p.first_at_best
       << ", \"behind_at_best\": " << p.behind_at_best << ", \"below_best\": " << p.below_best
       << ", \"ahead\": [" << p.ahead[0] << ", " << p.ahead[1] << ", " << p.ahead[2] << ", " << p.ahead[3]
       << "], \"levels_away\": [" << p.levels_away[0] << ", " << p.levels_away[1] << ", " << p.levels_away[2]
       << ", " << p.levels_away[3] << "]}";
  }
  js << "}";
}

}  // namespace

int main(int argc, char** argv) {
  if (argc < 2) {
    std::cerr << "usage: itch_audit <file[.gz]> [--window N] [--no-shadow] [--replace-keeps-place] [--exceptions-csv out.csv] [--json out.json]\n";
    return 2;
  }
  std::size_t window = OrderBook::kDefaultWindowLevels;
  bool with_shadow = true;
  std::string exceptions_csv;
  itch::ReplacePriority replace_priority = itch::ReplacePriority::ToBack;
  std::string json_out;
  for (int i = 2; i < argc; ++i) {
    if (std::strcmp(argv[i], "--no-shadow") == 0) {
      with_shadow = false;
    } else if (std::strcmp(argv[i], "--replace-keeps-place") == 0) {
      replace_priority = itch::ReplacePriority::KeepIfSmallerSame;
    } else if (std::strcmp(argv[i], "--window") == 0 && i + 1 < argc) {
      char* end = nullptr;
      window = std::strtoul(argv[++i], &end, 10);
      if (*end != '\0') {
        std::cerr << "itch_audit: --window needs a number of levels\n";
        return 2;
      }
    } else if (std::strcmp(argv[i], "--exceptions-csv") == 0 && i + 1 < argc) {
      exceptions_csv = argv[++i];
    } else if (std::strcmp(argv[i], "--json") == 0 && i + 1 < argc) {
      json_out = argv[++i];
    } else {
      std::cerr << "itch_audit: unknown option " << argv[i] << "\n";
      return 2;
    }
  }
  try {
    OrderBook probe(window);
  } catch (const std::exception& e) {
    std::cerr << "itch_audit: " << e.what() << "\n";
    return 2;
  }

  auto d = std::make_unique<Driver>(window, with_shadow, replace_priority, exceptions_csv.empty() ? 20 : 1'000'000);
  const auto t0 = std::chrono::steady_clock::now();
  itch::StreamParser parser;
  try {
    itch::read_stream(argv[1], [&](const std::uint8_t* data, std::size_t n) { parser.feed(data, n, *d); });
    parser.finish();
  } catch (const std::exception& e) {
    std::cerr << "itch_audit: " << e.what() << "\n";
    return 2;
  }
  d->audit.finish();
  d->compare();  // end of day
  const double secs = std::chrono::duration<double>(std::chrono::steady_clock::now() - t0).count();

  const auto& st = d->audit.stats();
  const auto& rs = d->audit.replay().stats();
  print_places("plain executions (E): where the executed order stood", st.executions);
  print_places("executions at a price (C):", st.executions_at_price);
  const auto& sk = st.skipped;
  std::printf("orders passed over by plain executions: %llu (attributed %llu)\n", (unsigned long long)sk.orders,
              (unsigned long long)sk.attributed);
  std::printf("  next event: executed %llu, part cancelled %llu, deleted %llu, replaced %llu\n",
              (unsigned long long)sk.executed, (unsigned long long)sk.part_cancelled,
              (unsigned long long)sk.deleted, (unsigned long long)sk.replaced);
  std::printf("  after: same ns %llu, <1 ms %llu, <1 s %llu, later %llu\n", (unsigned long long)sk.delay[0],
              (unsigned long long)sk.delay[1], (unsigned long long)sk.delay[2], (unsigned long long)sk.delay[3]);
  std::printf("touch: crossed / locked episodes and their total time\n");
  for (std::size_t s = 0; s < itch::kSessions; ++s) {
    const auto& t = st.touch[s];
    std::printf("  %-13s crossed %llu (%.3f s), locked %llu (%.3f s)\n", itch::session_name(s),
                (unsigned long long)t.crossed, t.crossed_ns / 1e9, (unsigned long long)t.locked,
                t.locked_ns / 1e9);
  }
  if (with_shadow) {
    std::printf("OrderBook vs MapOrderBook: %llu checkpoints, %llu book comparisons, %llu different\n",
                (unsigned long long)d->checkpoints, (unsigned long long)d->books_compared,
                (unsigned long long)d->books_different);
  }
  std::printf("replay: %llu messages that did not land; replaces %llu, kept their place %llu\n",
              (unsigned long long)rs.errors(), (unsigned long long)rs.replaces,
              (unsigned long long)rs.replaces_in_place);
  if (!exceptions_csv.empty()) {
    std::ofstream csv(exceptions_csv);
    csv << "kind,symbol,time_ns,price,best,ahead\n";
    for (const auto& x : st.exceptions) {
      csv << x.kind << ',' << d->audit.replay().symbol(x.locate) << ',' << x.timestamp << ','
          << dollars(x.price) << ',' << dollars(x.best) << ',' << x.ahead << '\n';
    }
  }
  if (!st.exceptions.empty()) {
    std::printf("first exceptions (local only):\n");
    for (std::size_t i = 0; i < std::min<std::size_t>(20, st.exceptions.size()); ++i) {
      const auto& x = st.exceptions[i];
      std::printf("  %c %-8s %s price %s best %s ahead %zu\n", x.kind, d->audit.replay().symbol(x.locate).c_str(),
                  clock_time(x.timestamp).c_str(), dollars(x.price).c_str(), dollars(x.best).c_str(), x.ahead);
    }
  }
  std::printf("time: %.1f s\n", secs);

  if (!json_out.empty()) {
    std::ostringstream js;
    js << "{\n  \"window_levels\": " << window << ",\n";
    json_places(js, "executions", st.executions);
    js << ",\n";
    json_places(js, "executions_at_price", st.executions_at_price);
    js << ",\n  \"touch\": {";
    for (std::size_t s = 0; s < itch::kSessions; ++s) {
      const auto& t = st.touch[s];
      js << (s ? ", " : "") << "\"" << itch::session_name(s) << "\": {\"crossed\": " << t.crossed
         << ", \"crossed_ns\": " << t.crossed_ns << ", \"locked\": " << t.locked << ", \"locked_ns\": "
         << t.locked_ns << "}";
    }
    js << "},\n  \"passed_over\": {\"orders\": " << sk.orders << ", \"attributed\": " << sk.attributed
       << ", \"executed\": " << sk.executed << ", \"part_cancelled\": " << sk.part_cancelled
       << ", \"deleted\": " << sk.deleted << ", \"replaced\": " << sk.replaced << ", \"delay\": [" << sk.delay[0]
       << ", " << sk.delay[1] << ", " << sk.delay[2] << ", " << sk.delay[3] << "]";
    js << "},\n  \"shadow\": " << (with_shadow ? "true" : "false") << ",\n  \"checkpoints\": " << d->checkpoints
       << ",\n  \"books_compared\": " << d->books_compared << ",\n  \"books_different\": " << d->books_different
       << ",\n  \"did_not_land\": " << rs.errors() << ",\n  \"seconds\": " << secs << "\n}\n";
    std::ofstream(json_out) << js.str();
  }
  const bool ok = rs.errors() == 0 && d->books_different == 0;
  return ok ? 0 : 1;
}
