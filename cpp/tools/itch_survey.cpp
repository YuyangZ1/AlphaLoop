// itch_survey: measure the books of one ITCH day before rebuilding them.
//
//   itch_survey <file[.gz]> [--json out.json]
//
// The engine stores each side's price levels in one tick-indexed array that
// grows to cover every price that has rested on that side and never shrinks
// (OrderBook::BookSide::ensure, D-009), with at most kMaxWindowTicks levels.
// Real books may break that limit: a quote far from the market widens the
// window for the rest of the day. This tool tracks every live order and, per
// instrument and side, measures:
//
//   - the span of prices that ever rested (what the window must cover),
//   - the widest span of prices resting at the same time (what a window that
//     could shrink would need),
//   - the window the engine's growth rule would reach, in 1/10,000 ticks and,
//     where every price is a whole cent, in cent ticks,
//
// plus sub-penny prices, live orders at the peak, and the memory the engine's
// arrays would take. It prints aggregates only; nothing order-level is kept.

#include <algorithm>
#include <cstdlib>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <fstream>
#include <iostream>
#include <map>
#include <sstream>
#include <string>
#include <unordered_map>
#include <vector>

#include "alphaloop/itch.hpp"
#include "alphaloop/itch_file.hpp"
#include "alphaloop/order_book.hpp"

namespace itch = alphaloop::itch;

namespace {

constexpr std::int64_t kInitialHalfWindow = 2'048;  // as in order_book.cpp
constexpr std::int64_t kMaxWindow = static_cast<std::int64_t>(alphaloop::OrderBook::kMaxWindowTicks);
constexpr std::size_t kLevelBytes = 16;  // sizeof(OrderBook::Level): head, tail, total
constexpr std::size_t kNodeBytes = 40;   // sizeof(OrderBook::Node), padded
constexpr std::size_t kSlotBytes = 16;   // FlatIdMap slot: key, value, used flag

// The engine's window growth (OrderBook::BookSide::ensure), without the limit,
// so the size it would need is measured even past kMaxWindowTicks.
struct WindowSim {
  bool init = false;
  std::int64_t lo = 0, hi = 0;  // [lo, hi)
  void ensure(std::int64_t p) {
    if (init && p >= lo && p < hi) return;
    if (!init) {
      init = true;
      lo = p - kInitialHalfWindow;
      hi = p + kInitialHalfWindow;
      return;
    }
    const std::int64_t span = hi - lo;
    std::int64_t nlo = lo, nhi = hi;
    if (p < lo) nlo = std::min(p, lo - span);
    if (p >= hi) nhi = std::max(p + 1, hi + span);
    lo = nlo;
    hi = nhi;
  }
  std::int64_t size() const { return init ? hi - lo : 0; }
};

// Every price at or above $1 is a whole cent (Reg NMS sub-penny rule; the
// survey counts exceptions). Below $1 the feed uses 1/10,000 ticks. This
// index keeps both exact and is monotonic in price.
inline std::int64_t level_index(std::uint32_t price4) {
  return price4 < 10'000 ? price4 : 10'000 + (price4 - 10'000) / 100;
}

// Histogram of distances in levels, by powers of 4 up to 4^10.
struct Hist {
  std::uint64_t n[12]{};
  void add(std::int64_t d) {
    int b = 0;
    std::int64_t lim = 1;
    while (b < 11 && d > lim) {
      lim *= 4;
      ++b;
    }
    ++n[b];
  }
};

struct Side {
  std::uint32_t min_price = UINT32_MAX, max_price = 0;  // over the day
  std::map<std::uint32_t, std::uint32_t> live;          // price -> live orders
  std::uint32_t max_live_span = 0;                       // widest simultaneous span
  WindowSim win4;                                        // 1/10,000 ticks
  WindowSim win_cent;                                    // cent ticks
  bool any = false;
};

struct Book {
  std::string symbol;
  Side side[2];  // 0 bid, 1 ask
  bool all_cents = true;
  std::uint64_t adds = 0, live_orders = 0, peak_live = 0;
};

struct Live {
  std::uint32_t price;
  std::uint32_t shares;
  std::uint16_t locate;
  std::uint8_t side;
};

struct Survey {
  std::vector<Book> books = std::vector<Book>(65536);
  std::unordered_map<std::uint64_t, Live> orders;
  std::uint64_t live_total = 0, peak_live_total = 0, peak_time = 0;
  std::uint64_t adds = 0, adds_sub_dollar = 0, sub_penny_below_1 = 0, sub_penny_at_or_above_1 = 0;
  std::uint64_t unknown_refs = 0, duplicate_refs = 0, overfills = 0;
  Hist add_distance;   // new order's level distance from its side's best
  Hist best_jump;      // distance the best moves when the best level empties
  std::uint64_t adds_to_empty_side = 0;

  Survey() { orders.reserve(std::size_t{1} << 24); }

  void add(std::uint16_t locate, std::uint64_t ref, char side_char, std::uint32_t shares,
           std::uint32_t price, std::uint64_t ts) {
    ++adds;
    if (price < 10'000) ++adds_sub_dollar;
    if (price % 100 != 0) ++(price < 10'000 ? sub_penny_below_1 : sub_penny_at_or_above_1);
    Book& b = books[locate];
    const int s = side_char == 'B' ? 0 : 1;
    Side& sd = b.side[s];
    if (price % 100 != 0) b.all_cents = false;
    if (sd.live.empty()) {
      ++adds_to_empty_side;
    } else {
      const std::uint32_t best = s == 0 ? sd.live.rbegin()->first : sd.live.begin()->first;
      add_distance.add(std::abs(level_index(price) - level_index(best)));
    }
    sd.any = true;
    sd.min_price = std::min(sd.min_price, price);
    sd.max_price = std::max(sd.max_price, price);
    sd.win4.ensure(price);
    sd.win_cent.ensure(price / 100);
    ++sd.live[price];
    sd.max_live_span = std::max(sd.max_live_span, sd.live.rbegin()->first - sd.live.begin()->first);
    ++b.adds;
    b.peak_live = std::max(b.peak_live, ++b.live_orders);
    if (!orders.emplace(ref, Live{price, shares, locate, static_cast<std::uint8_t>(s)}).second) ++duplicate_refs;
    if (++live_total > peak_live_total) {
      peak_live_total = live_total;
      peak_time = ts;
    }
  }

  void remove(std::unordered_map<std::uint64_t, Live>::iterator it) {
    const Live& o = it->second;
    Book& b = books[o.locate];
    auto& live = b.side[o.side].live;
    auto lv = live.find(o.price);
    if (--lv->second == 0) {
      const bool was_best = o.side == 0 ? o.price == live.rbegin()->first : o.price == live.begin()->first;
      live.erase(lv);
      if (was_best && !live.empty()) {
        const std::uint32_t nb = o.side == 0 ? live.rbegin()->first : live.begin()->first;
        best_jump.add(std::abs(level_index(nb) - level_index(o.price)));
      }
    }
    --b.live_orders;
    --live_total;
    orders.erase(it);
  }

  // Executions and partial cancels: shares come off; the order dies at zero.
  void reduce(std::uint64_t ref, std::uint32_t shares) {
    auto it = orders.find(ref);
    if (it == orders.end()) {
      ++unknown_refs;
      return;
    }
    if (shares > it->second.shares) ++overfills;
    if (shares >= it->second.shares) {
      remove(it);
    } else {
      it->second.shares -= shares;
    }
  }

  void on(const itch::AddOrder& m) { add(m.h.locate, m.ref, m.side, m.shares, m.price, m.h.timestamp); }
  void on(const itch::OrderExecuted& m) { reduce(m.ref, m.shares); }
  void on(const itch::OrderExecutedWithPrice& m) { reduce(m.ref, m.shares); }
  void on(const itch::OrderCancel& m) { reduce(m.ref, m.shares); }
  void on(const itch::OrderDelete& m) {
    auto it = orders.find(m.ref);
    if (it == orders.end()) {
      ++unknown_refs;
      return;
    }
    remove(it);
  }
  void on(const itch::OrderReplace& m) {
    auto it = orders.find(m.old_ref);
    if (it == orders.end()) {
      ++unknown_refs;
      return;
    }
    const char side = it->second.side == 0 ? 'B' : 'S';
    const std::uint16_t locate = it->second.locate;
    remove(it);
    add(locate, m.new_ref, side, m.shares, m.price, m.h.timestamp);
  }
  void on(const itch::StockDirectory& m) { books[m.h.locate].symbol = std::string(m.stock.view()); }
  template <class T>
  void on(const T&) {}
  void on_other(const itch::Header&) {}
};

std::string clock_time(std::uint64_t ns) {
  const std::uint64_t s = ns / 1'000'000'000;
  char buf[16];
  std::snprintf(buf, sizeof buf, "%02llu:%02llu:%02llu", static_cast<unsigned long long>(s / 3600),
                static_cast<unsigned long long>(s / 60 % 60), static_cast<unsigned long long>(s % 60));
  return buf;
}

std::string dollars(std::int64_t price4) {
  char buf[32];
  std::snprintf(buf, sizeof buf, "$%.2f", static_cast<double>(price4) / 10'000.0);
  return buf;
}

std::string mib(double bytes) {
  char buf[32];
  std::snprintf(buf, sizeof buf, "%.1f MiB", bytes / (1024.0 * 1024.0));
  return buf;
}

// Value at quantile q of a sorted vector.
template <class T>
T quantile(const std::vector<T>& v, double q) {
  if (v.empty()) return T{};
  return v[static_cast<std::size_t>(q * static_cast<double>(v.size() - 1) + 0.5)];
}

std::size_t pow2_at_least(std::size_t n) {
  std::size_t c = 16;
  while (c < n) c <<= 1;
  return c;
}

}  // namespace

int main(int argc, char** argv) {
  if (argc < 2) {
    std::cerr << "usage: itch_survey <file[.gz]> [--json out.json]\n";
    return 2;
  }
  std::string json_out;
  for (int i = 2; i + 1 < argc; ++i) {
    if (std::strcmp(argv[i], "--json") == 0) json_out = argv[i + 1];
  }

  Survey sv;
  itch::StreamParser parser;
  try {
    itch::read_stream(argv[1], [&](const std::uint8_t* d, std::size_t n) { parser.feed(d, n, sv); });
    parser.finish();
  } catch (const std::exception& e) {
    std::cerr << "error: " << e.what() << "\n";
    return 1;
  }

  // ---- Per side ------------------------------------------------------------------
  struct SideRow {
    std::string symbol;
    char side;
    std::int64_t day_span, live_span, win4, win_used;
    std::uint32_t min_price, max_price;
    bool cents;
  };
  std::vector<SideRow> rows;
  double bytes_levels4 = 0, bytes_levels_best = 0, bytes_nodes = 0, bytes_index = 0;
  std::uint64_t over4 = 0, over_best = 0, books_cents = 0, books_any = 0;
  std::vector<std::int64_t> day_spans, live_spans, wins4, wins_best;
  std::uint64_t max_peak_book = 0;
  std::string max_peak_symbol;
  for (const Book& b : sv.books) {
    if (b.adds == 0) continue;
    ++books_any;
    if (b.all_cents) ++books_cents;
    bytes_nodes += static_cast<double>(b.peak_live) * kNodeBytes;
    bytes_index += static_cast<double>(pow2_at_least(2 * b.peak_live)) * kSlotBytes;
    if (b.peak_live > max_peak_book) {
      max_peak_book = b.peak_live;
      max_peak_symbol = b.symbol;
    }
    for (int s = 0; s < 2; ++s) {
      const Side& sd = b.side[s];
      if (!sd.any) continue;
      const std::int64_t w4 = sd.win4.size();
      const std::int64_t wbest = b.all_cents ? sd.win_cent.size() : w4;
      rows.push_back({b.symbol, s == 0 ? 'B' : 'S', static_cast<std::int64_t>(sd.max_price) - sd.min_price,
                      sd.max_live_span, w4, wbest, sd.min_price, sd.max_price, b.all_cents});
      bytes_levels4 += static_cast<double>(w4) * kLevelBytes;
      bytes_levels_best += static_cast<double>(wbest) * kLevelBytes;
      if (w4 > kMaxWindow) ++over4;
      if (wbest > kMaxWindow) ++over_best;
      day_spans.push_back(rows.back().day_span);
      live_spans.push_back(sd.max_live_span);
      wins4.push_back(w4);
      wins_best.push_back(wbest);
    }
  }
  std::sort(day_spans.begin(), day_spans.end());
  std::sort(live_spans.begin(), live_spans.end());
  std::sort(wins4.begin(), wins4.end());
  std::sort(wins_best.begin(), wins_best.end());
  std::sort(rows.begin(), rows.end(), [](const SideRow& a, const SideRow& b) { return a.win4 > b.win4; });

  auto pct_line = [](const char* name, const std::vector<std::int64_t>& v, bool money) {
    std::cout << "  " << name;
    for (double q : {0.5, 0.9, 0.99, 1.0}) {
      const auto x = quantile(v, q);
      std::cout << "  p" << (q == 1.0 ? std::string("max") : std::to_string(static_cast<int>(q * 100))) << " "
                << (money ? dollars(x) : std::to_string(x));
    }
    std::cout << "\n";
  };

  std::cout << "books with orders     " << books_any << " (" << rows.size() << " sides)\n"
            << "add orders            " << sv.adds << " (incl. the new side of replaces)\n"
            << "  below $1            " << sv.adds_sub_dollar << "\n"
            << "  sub-penny, < $1     " << sv.sub_penny_below_1 << "\n"
            << "  sub-penny, >= $1    " << sv.sub_penny_at_or_above_1 << "\n"
            << "books all whole cents " << books_cents << "\n"
            << "live orders, peak     " << sv.peak_live_total << " at " << clock_time(sv.peak_time) << "\n"
            << "live orders, end      " << sv.live_total << "\n"
            << "largest book, peak    " << max_peak_book << " live orders (" << max_peak_symbol << ")\n"
            << "unknown refs          " << sv.unknown_refs << "\n"
            << "duplicate refs        " << sv.duplicate_refs << "\n"
            << "over-fills            " << sv.overfills << "\n\n"
            << "per side (prices in dollars)\n";
  pct_line("span over the day    ", day_spans, true);
  pct_line("widest live span     ", live_spans, true);
  std::cout << "per side (levels)\n";
  pct_line("engine window, 1e-4  ", wins4, false);
  pct_line("engine window, best  ", wins_best, false);
  std::cout << "\nsides over the window limit (" << kMaxWindow << " levels)\n"
            << "  1e-4 ticks          " << over4 << "\n"
            << "  cent ticks where possible " << over_best << "\n\n"
            << "memory the engine would take for all books\n"
            << "  levels, 1e-4 ticks  " << mib(bytes_levels4) << "\n"
            << "  levels, best tick   " << mib(bytes_levels_best) << "\n"
            << "  order nodes (peak)  " << mib(bytes_nodes) << "\n"
            << "  order index (peak)  " << mib(bytes_index) << "\n\n"
            << "distance in levels (cent ticks at or above $1, 1e-4 below)\n";
  auto hist_line = [](const char* name, const Hist& h) {
    std::uint64_t total = 0;
    for (auto c : h.n) total += c;
    std::cout << "  " << name << " (" << total << ")\n";
    std::int64_t lim = 1;
    std::uint64_t cum = 0;
    for (int b = 0; b < 12; ++b) {
      cum += h.n[b];
      if (b < 11) {
        std::printf("    <= %9lld  %12llu  cumulative %.6f\n", static_cast<long long>(lim),
                    static_cast<unsigned long long>(h.n[b]), static_cast<double>(cum) / static_cast<double>(total));
      } else {
        std::printf("    >  %9lld  %12llu  cumulative %.6f\n", static_cast<long long>(lim / 4),
                    static_cast<unsigned long long>(h.n[b]), static_cast<double>(cum) / static_cast<double>(total));
      }
      lim *= 4;
    }
  };
  hist_line("new order from its side's best", sv.add_distance);
  hist_line("best moves when the best level empties", sv.best_jump);
  std::cout << "  adds to an empty side " << sv.adds_to_empty_side << "\n\n"
            << "widest windows (1e-4 ticks)\n";
  for (std::size_t i = 0; i < std::min<std::size_t>(rows.size(), 12); ++i) {
    const auto& r = rows[i];
    std::printf("  %-8s %c  %s .. %s  live span %s  window %lld%s\n", r.symbol.c_str(), r.side,
                dollars(r.min_price).c_str(), dollars(r.max_price).c_str(), dollars(r.live_span).c_str(),
                static_cast<long long>(r.win4), r.cents ? "  (whole cents)" : "");
  }

  if (!json_out.empty()) {
    std::ostringstream js;
    auto q4 = [&](const std::vector<std::int64_t>& v) {
      std::ostringstream o;
      o << "{\"p50\": " << quantile(v, 0.5) << ", \"p90\": " << quantile(v, 0.9) << ", \"p99\": "
        << quantile(v, 0.99) << ", \"max\": " << quantile(v, 1.0) << "}";
      return o.str();
    };
    js << "{\n  \"books\": " << books_any << ",\n  \"sides\": " << rows.size()
       << ",\n  \"adds\": " << sv.adds << ",\n  \"adds_below_1\": " << sv.adds_sub_dollar
       << ",\n  \"sub_penny_below_1\": " << sv.sub_penny_below_1
       << ",\n  \"sub_penny_at_or_above_1\": " << sv.sub_penny_at_or_above_1
       << ",\n  \"books_all_cents\": " << books_cents << ",\n  \"peak_live_orders\": " << sv.peak_live_total
       << ",\n  \"peak_live_time_ns\": " << sv.peak_time << ",\n  \"end_live_orders\": " << sv.live_total
       << ",\n  \"largest_book_peak_live\": " << max_peak_book << ",\n  \"unknown_refs\": " << sv.unknown_refs
       << ",\n  \"duplicate_refs\": " << sv.duplicate_refs << ",\n  \"overfills\": " << sv.overfills
       << ",\n  \"day_span_price4\": " << q4(day_spans) << ",\n  \"live_span_price4\": " << q4(live_spans)
       << ",\n  \"window_levels_1e4\": " << q4(wins4) << ",\n  \"window_levels_best\": " << q4(wins_best)
       << ",\n  \"sides_over_limit_1e4\": " << over4 << ",\n  \"sides_over_limit_best\": " << over_best
       << ",\n  \"bytes_levels_1e4\": " << static_cast<std::uint64_t>(bytes_levels4)
       << ",\n  \"bytes_levels_best\": " << static_cast<std::uint64_t>(bytes_levels_best)
       << ",\n  \"bytes_nodes\": " << static_cast<std::uint64_t>(bytes_nodes)
       << ",\n  \"bytes_index\": " << static_cast<std::uint64_t>(bytes_index) << "\n}\n";
    std::ofstream(json_out) << js.str();
  }
  return 0;
}
