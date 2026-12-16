// itch_stats: read one TotalView-ITCH 5.0 day and report what is in it.
//
//   itch_stats <file[.gz]> [--json out.json] [--symbol SYM]
//
// Counts messages and bytes by type and checks the stream's structure: every
// message has its type's length, the day opens with the start-of-messages
// event and closes with the end-of-messages event as its last message,
// timestamps never go backwards, and every stock message names a locate code
// from the day's stock directory. Prints a summary, and writes the aggregate
// counts as JSON if asked. Nothing order-level is written.

#include <algorithm>
#include <array>
#include <chrono>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <fstream>
#include <iostream>
#include <map>
#include <sstream>
#include <string>
#include <vector>

#include "alphaloop/itch.hpp"
#include "alphaloop/itch_file.hpp"

namespace itch = alphaloop::itch;

namespace {

std::string clock_time(std::uint64_t ns) {
  const std::uint64_t s = ns / 1'000'000'000;
  char buf[32];
  std::snprintf(buf, sizeof buf, "%02llu:%02llu:%02llu.%03llu",
                static_cast<unsigned long long>(s / 3600),
                static_cast<unsigned long long>(s / 60 % 60),
                static_cast<unsigned long long>(s % 60),
                static_cast<unsigned long long>(ns / 1'000'000 % 1000));
  return buf;
}

struct Stats {
  std::array<std::uint64_t, 256> count{};
  std::uint64_t first_ts = 0, last_ts = 0, ts_decreases = 0;
  bool any = false;
  char first_type = 0, last_type = 0, last_event = 0;
  std::vector<std::pair<char, std::uint64_t>> events;  // system events, in order
  std::vector<bool> directory;                         // locate codes seen in R
  std::vector<std::string> directory_symbol;           // symbol of each locate code
  std::vector<std::string> duplicates;                 // repeated R messages, described
  std::uint64_t instruments = 0, directory_resent = 0, locate_conflicts = 0, unknown_locates = 0;
  std::uint64_t add_shares = 0, executed_shares = 0, executed_with_price_printable = 0;
  std::uint64_t cancelled_shares = 0, trade_shares = 0, cross_shares = 0;
  std::uint64_t max_ref = 0;
  std::uint32_t max_price = 0;
  std::map<char, std::uint64_t> trading_states;  // H messages by state
  std::string watch;                              // --symbol: count its messages
  std::uint16_t watch_locate = 0;
  std::uint64_t watch_all = 0, watch_book = 0;

  void header(const itch::Header& h) {
    ++count[static_cast<unsigned char>(h.type)];
    if (!any) {
      any = true;
      first_type = h.type;
      first_ts = h.timestamp;
    } else if (h.timestamp < last_ts) {
      ++ts_decreases;
    }
    last_ts = h.timestamp;
    last_type = h.type;
  }
  void stock_message(const itch::Header& h) {
    if (h.locate >= directory.size() || !directory[h.locate]) ++unknown_locates;
    if (watch_locate != 0 && h.locate == watch_locate) {
      ++watch_all;
      if (std::strchr("AFECXDU", h.type)) ++watch_book;
    }
  }
  void price(std::uint32_t p) { max_price = std::max(max_price, p); }
  void ref(std::uint64_t r) { max_ref = std::max(max_ref, r); }

  void on(const itch::SystemEvent& m) {
    header(m.h);
    events.emplace_back(m.code, m.h.timestamp);
    last_event = m.code;
  }
  void on(const itch::StockDirectory& m) {
    header(m.h);
    if (m.h.locate >= directory.size()) {
      directory.resize(m.h.locate + 1u, false);
      directory_symbol.resize(m.h.locate + 1u);
    }
    const std::string sym(m.stock.view());
    if (directory[m.h.locate]) {
      // NASDAQ re-sends a directory entry when an attribute changes. The same
      // symbol again is an update; a different symbol under the same locate
      // code would make every later message for it ambiguous.
      const bool same = directory_symbol[m.h.locate] == sym;
      ++(same ? directory_resent : locate_conflicts);
      duplicates.push_back("locate " + std::to_string(m.h.locate) + " " + directory_symbol[m.h.locate] +
                           (same ? " re-sent" : " reassigned to " + sym) + " at " + clock_time(m.h.timestamp));
      return;
    }
    directory[m.h.locate] = true;
    directory_symbol[m.h.locate] = sym;
    if (!watch.empty() && sym == watch) watch_locate = m.h.locate;
    ++instruments;
  }
  void on(const itch::TradingAction& m) {
    header(m.h);
    stock_message(m.h);
    ++trading_states[m.state];
  }
  void on(const itch::AddOrder& m) {
    header(m.h);
    stock_message(m.h);
    add_shares += m.shares;
    price(m.price);
    ref(m.ref);
  }
  void on(const itch::OrderExecuted& m) {
    header(m.h);
    stock_message(m.h);
    executed_shares += m.shares;
  }
  void on(const itch::OrderExecutedWithPrice& m) {
    header(m.h);
    stock_message(m.h);
    executed_shares += m.shares;
    if (m.printable) ++executed_with_price_printable;
  }
  void on(const itch::OrderCancel& m) {
    header(m.h);
    stock_message(m.h);
    cancelled_shares += m.shares;
  }
  void on(const itch::OrderDelete& m) {
    header(m.h);
    stock_message(m.h);
  }
  void on(const itch::OrderReplace& m) {
    header(m.h);
    stock_message(m.h);
    price(m.price);
    ref(m.new_ref);
  }
  void on(const itch::Trade& m) {
    header(m.h);
    stock_message(m.h);
    trade_shares += m.shares;
  }
  void on(const itch::CrossTrade& m) {
    header(m.h);
    stock_message(m.h);
    cross_shares += m.shares;
  }
  void on(const itch::BrokenTrade& m) { header(m.h); }
  void on_other(const itch::Header& h) { header(h); }
};

const char* kTypes = "SRHYLVWKJhAFECXDUPQBINO";

}  // namespace

int main(int argc, char** argv) {
  if (argc < 2) {
    std::cerr << "usage: itch_stats <file[.gz]> [--json out.json]\n";
    return 2;
  }
  const std::string path = argv[1];
  std::string json_out;
  for (int i = 2; i + 1 < argc; ++i) {
    if (std::strcmp(argv[i], "--json") == 0) json_out = argv[i + 1];
  }

  Stats stats;
  for (int i = 2; i + 1 < argc; ++i) {
    if (std::strcmp(argv[i], "--symbol") == 0) stats.watch = argv[i + 1];
  }
  itch::StreamParser parser;
  const auto t0 = std::chrono::steady_clock::now();
  itch::ReadStats read;
  try {
    read = itch::read_stream(path, [&](const std::uint8_t* d, std::size_t n) {
      parser.feed(d, n, stats);
    });
    parser.finish();
  } catch (const std::exception& e) {
    std::cerr << "error: " << e.what() << "\n";
    return 1;
  }
  const double secs = std::chrono::duration<double>(std::chrono::steady_clock::now() - t0).count();

  // Structure checks.
  const bool opens = stats.first_type == 'S' && !stats.events.empty() && stats.events.front().first == 'O';
  const bool closes = stats.last_type == 'S' && stats.last_event == 'C';
  std::string event_order;
  for (const auto& e : stats.events) event_order += e.first;

  std::uint64_t book_messages = 0;
  for (char t : std::string("AFECXDU")) book_messages += stats.count[static_cast<unsigned char>(t)];

  std::cout << "file            " << path << "\n"
            << "compressed      " << read.file_bytes << " bytes" << (read.gzip ? " (gzip)" : "") << "\n"
            << "stream          " << read.stream_bytes << " bytes\n"
            << "messages        " << parser.messages() << "\n"
            << "book messages   " << book_messages << " (A F E C X D U)\n"
            << "instruments     " << stats.instruments << "\n"
            << "time span       " << clock_time(stats.first_ts) << " to " << clock_time(stats.last_ts) << "\n"
            << "system events   ";
  for (const auto& e : stats.events) std::cout << e.first << "@" << clock_time(e.second) << " ";
  std::cout << "\n"
            << "read + parse    " << secs << " s, " << parser.messages() / secs / 1e6 << " M messages/s, "
            << read.stream_bytes / secs / 1e6 << " MB/s\n\nby type\n";
  for (const char* t = kTypes; *t; ++t) {
    const auto c = stats.count[static_cast<unsigned char>(*t)];
    std::printf("  %c  %12llu  %3zu bytes\n", *t, static_cast<unsigned long long>(c), itch::message_length(*t));
  }
  std::cout << "\nchecks\n"
            << "  opens with start-of-messages   " << (opens ? "yes" : "NO") << "\n"
            << "  last message is end-of-messages " << (closes ? "yes" : "NO") << "\n"
            << "  bytes consumed = stream bytes   " << (parser.bytes() == read.stream_bytes ? "yes" : "NO") << "\n"
            << "  timestamp decreases             " << stats.ts_decreases << "\n"
            << "  directory entries re-sent       " << stats.directory_resent << "\n"
            << "  locate codes reassigned         " << stats.locate_conflicts << "\n"
            << "  messages with unknown locate    " << stats.unknown_locates << "\n";
  for (const auto& d : stats.duplicates) std::cout << "    " << d << "\n";
  if (!stats.watch.empty()) {
    std::cout << "  " << stats.watch << " (locate " << stats.watch_locate << "): " << stats.watch_all
              << " stock messages after the directory, " << stats.watch_book << " book messages\n";
  }
  std::cout
            << "  largest order reference         " << stats.max_ref << "\n"
            << "  largest price                   " << stats.max_price / 10000.0 << "\n";

  if (!json_out.empty()) {
    std::ostringstream js;
    js << "{\n  \"file\": \"" << path.substr(path.find_last_of('/') + 1) << "\",\n"
       << "  \"compressed_bytes\": " << read.file_bytes << ",\n"
       << "  \"stream_bytes\": " << read.stream_bytes << ",\n"
       << "  \"messages\": " << parser.messages() << ",\n"
       << "  \"book_messages\": " << book_messages << ",\n"
       << "  \"instruments\": " << stats.instruments << ",\n"
       << "  \"first_timestamp_ns\": " << stats.first_ts << ",\n"
       << "  \"last_timestamp_ns\": " << stats.last_ts << ",\n"
       << "  \"system_events\": \"" << event_order << "\",\n"
       << "  \"read_parse_seconds\": " << secs << ",\n"
       << "  \"by_type\": {";
    bool first = true;
    for (const char* t = kTypes; *t; ++t) {
      js << (first ? "" : ",") << "\n    \"" << *t << "\": " << stats.count[static_cast<unsigned char>(*t)];
      first = false;
    }
    js << "\n  },\n"
       << "  \"shares\": {\"added\": " << stats.add_shares << ", \"executed\": " << stats.executed_shares
       << ", \"cancelled\": " << stats.cancelled_shares << ", \"trade_non_displayed\": " << stats.trade_shares
       << ", \"cross\": " << stats.cross_shares << "},\n"
       << "  \"trading_actions\": {";
    first = true;
    for (const auto& [state, c] : stats.trading_states) {
      js << (first ? "" : ", ") << "\"" << state << "\": " << c;
      first = false;
    }
    js << "},\n  \"checks\": {\"opens\": " << (opens ? "true" : "false")
       << ", \"closes\": " << (closes ? "true" : "false")
       << ", \"bytes_match\": " << (parser.bytes() == read.stream_bytes ? "true" : "false")
       << ", \"timestamp_decreases\": " << stats.ts_decreases
       << ", \"directory_resent\": " << stats.directory_resent
       << ", \"locate_conflicts\": " << stats.locate_conflicts
       << ", \"unknown_locates\": " << stats.unknown_locates << "},\n"
       << "  \"largest_order_ref\": " << stats.max_ref << ",\n"
       << "  \"largest_price4\": " << stats.max_price << "\n}\n";
    std::ofstream(json_out) << js.str();
  }
  const bool ok = opens && closes && parser.bytes() == read.stream_bytes && stats.ts_decreases == 0 &&
                  stats.locate_conflicts == 0 && stats.unknown_locates == 0;
  std::cout << "\n" << (ok ? "all checks pass" : "CHECKS FAILED") << "\n";
  return ok ? 0 : 1;
}
