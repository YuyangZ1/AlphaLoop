// itch_queue: the order records of the queue-position study (D-026).
//
//   itch_queue <file[.gz]> --out DIR [--top N] [--book opt|map]
//
// Reads the day twice (itch_queue.hpp). Pass 1 counts each instrument's
// executions in market hours and finds the open and the close. Pass 2 replays
// the day and writes one record for each order added to the N most active
// instruments (default 500) at its side's best price or better, from 30
// minutes after the open to 30 minutes before the close.
//
// Writes into DIR:
//   orders.bin.gz  a 16-byte header ("ALQS", version, record size, 0) and
//                  the records, gzip level 1; the count is the size over the
//                  record size;
//   stocks.csv     rank, locate, symbol, executions, issue classification
//                  and ETP flag of the chosen instruments;
//   summary.json   counts, checks and time.
// Exits 0 when the replay is consistent (every message landed, every book
// empty at the end) and every record was written; 1 otherwise; 2 on bad input.

#include <sys/resource.h>
#include <zlib.h>

#include <chrono>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <memory>
#include <sstream>
#include <string>
#include <vector>

#include "alphaloop/itch.hpp"
#include "alphaloop/itch_file.hpp"
#include "alphaloop/itch_queue.hpp"
#include "alphaloop/map_order_book.hpp"
#include "alphaloop/order_book.hpp"

namespace itch = alphaloop::itch;
namespace fs = std::filesystem;
using alphaloop::MapOrderBook;
using alphaloop::OrderBook;

namespace {

std::uint64_t peak_rss_bytes() {
  rusage ru{};
  getrusage(RUSAGE_SELF, &ru);
#ifdef __APPLE__
  return static_cast<std::uint64_t>(ru.ru_maxrss);
#else
  return static_cast<std::uint64_t>(ru.ru_maxrss) * 1024;
#endif
}

std::string clock_time(std::uint64_t ns) {
  const std::uint64_t s = ns / itch::kSecondNs;
  char buf[16];
  std::snprintf(buf, sizeof buf, "%02u:%02u:%02u", static_cast<unsigned>(s / 3600),
                static_cast<unsigned>(s / 60 % 60), static_cast<unsigned>(s % 60));
  return buf;
}

// The header, then the records through a buffer, into one gzip stream.
class RecordWriter {
 public:
  explicit RecordWriter(const std::string& path) : file_(gzopen(path.c_str(), "wb1")) {
    if (file_ == nullptr) throw std::runtime_error("cannot open " + path);
    buf_.reserve(kBuffer);
    std::uint32_t h[4] = {0, itch::kQueueRecordVersion, sizeof(itch::QueueRecord), 0};
    std::memcpy(&h[0], "ALQS", 4);
    put(h, sizeof h);
  }
  ~RecordWriter() {
    if (file_ != nullptr) gzclose(file_);
  }
  void add(const itch::QueueRecord& r) {
    buf_.insert(buf_.end(), reinterpret_cast<const char*>(&r), reinterpret_cast<const char*>(&r) + sizeof r);
    if (buf_.size() >= kBuffer) flush();
    ++count_;
  }
  void flush() {
    if (!buf_.empty()) put(buf_.data(), buf_.size());
    buf_.clear();
  }
  bool close() {
    flush();
    const int rc = gzclose(file_);
    file_ = nullptr;
    return rc == Z_OK;
  }
  std::uint64_t count() const { return count_; }

 private:
  static constexpr std::size_t kBuffer = std::size_t{4} << 20;
  void put(const void* p, std::size_t n) {
    if (gzwrite(file_, p, static_cast<unsigned>(n)) != static_cast<int>(n)) {
      throw std::runtime_error("write failed");
    }
  }
  gzFile file_;
  std::vector<char> buf_;
  std::uint64_t count_ = 0;
};

template <class Book>
int run(const std::string& path, const fs::path& out, std::size_t top_n, const char* book_name,
        typename itch::QueueStudy<Book>::MakeBook make) {
  const auto t0 = std::chrono::steady_clock::now();

  // Pass 1.
  itch::ExecutionCount count;
  {
    itch::StreamParser parser;
    itch::read_stream(path, [&](const std::uint8_t* d, std::size_t n) { parser.feed(d, n, count); });
    parser.finish();
  }
  if (!count.open() || !count.close()) {
    std::cerr << "itch_queue: no market open (Q) or close (M) system event\n";
    return 1;
  }
  const std::uint64_t start = *count.open() + 30 * itch::kMinuteNs;
  const std::uint64_t end = *count.close() - 30 * itch::kMinuteNs;
  const std::vector<std::uint16_t> chosen = count.top(top_n);
  const double pass1 = std::chrono::duration<double>(std::chrono::steady_clock::now() - t0).count();

  {
    std::ofstream csv(out / "stocks.csv");
    csv << "rank,locate,symbol,executions,issue_classification,etp\n";
    for (std::size_t i = 0; i < chosen.size(); ++i) {
      const std::uint16_t l = chosen[i];
      csv << i + 1 << "," << l << "," << count.symbol(l) << "," << count.count(l) << ","
          << count.issue_classification(l) << "," << count.etp(l) << "\n";
    }
  }

  // Pass 2.
  auto writer = std::make_unique<RecordWriter>((out / "orders.bin.gz").string());
  auto study = std::make_unique<itch::QueueStudy<Book>>(
      chosen, start, end, [&](const itch::QueueRecord& r) { writer->add(r); }, std::move(make));
  std::uint64_t messages = 0;
  {
    itch::StreamParser parser;
    itch::read_stream(path, [&](const std::uint8_t* d, std::size_t n) { parser.feed(d, n, *study); });
    parser.finish();
    messages = parser.messages();
  }
  study->finish();
  const bool written = writer->close();
  const std::uint64_t records = writer->count();
  writer.reset();
  const double secs = std::chrono::duration<double>(std::chrono::steady_clock::now() - t0).count();

  const auto& rs = study->replay_stats();
  const auto& qs = study->stats();
  std::uint64_t books_not_empty = 0;
  study->replay().for_each_book([&](std::uint16_t, const Book& b) { books_not_empty += b.order_count() != 0; });
  const bool ok = written && rs.errors() == 0 && rs.live_orders == 0 && books_not_empty == 0 &&
                  qs.records == records && qs.age_missing == 0;
  const auto bin_bytes = fs::file_size(out / "orders.bin.gz");

  std::printf("book: %s\nopen %s, close %s; window %s to %s\n", book_name, clock_time(*count.open()).c_str(),
              clock_time(*count.close()).c_str(), clock_time(start).c_str(), clock_time(end).c_str());
  std::printf("instruments: %zu chosen (top %zu by executions in market hours)\n", chosen.size(), top_n);
  std::printf("adds followed %llu, in the window %llu; records %llu: open %llu, filled %llu, cancelled %llu, "
              "replaced %llu\n",
              (unsigned long long)qs.adds_followed, (unsigned long long)qs.adds_in_window,
              (unsigned long long)records, (unsigned long long)qs.outcomes[0], (unsigned long long)qs.outcomes[1],
              (unsigned long long)qs.outcomes[2], (unsigned long long)qs.outcomes[3]);
  std::printf("midpoints after fills: %llu resolved, %llu none; age missing %llu\n",
              (unsigned long long)qs.markouts, (unsigned long long)qs.markouts_no_mid,
              (unsigned long long)qs.age_missing);
  std::printf("replay: %llu messages, %llu did not land, %llu live at the end, %llu books not empty\n",
              (unsigned long long)messages, (unsigned long long)rs.errors(), (unsigned long long)rs.live_orders,
              (unsigned long long)books_not_empty);
  std::printf("output: %.0f MB; time %.1f s (pass 1 %.1f s), peak memory %.0f MB\n", bin_bytes / 1e6, secs, pass1,
              peak_rss_bytes() / 1e6);
  std::printf("result: %s\n", ok ? "consistent" : "NOT CONSISTENT");

  std::ostringstream js;
  js << "{\n  \"book\": \"" << book_name << "\",\n  \"open\": " << *count.open() << ",\n  \"close\": "
     << *count.close() << ",\n  \"window_start\": " << start << ",\n  \"window_end\": " << end
     << ",\n  \"top\": " << top_n << ",\n  \"instruments\": " << chosen.size() << ",\n  \"messages\": " << messages
     << ",\n  \"adds_followed\": " << qs.adds_followed << ",\n  \"adds_in_window\": " << qs.adds_in_window
     << ",\n  \"records\": " << records << ",\n  \"outcomes\": {\"open\": " << qs.outcomes[0]
     << ", \"filled\": " << qs.outcomes[1] << ", \"cancelled\": " << qs.outcomes[2]
     << ", \"replaced\": " << qs.outcomes[3] << "},\n  \"markouts\": " << qs.markouts
     << ",\n  \"markouts_no_mid\": " << qs.markouts_no_mid << ",\n  \"age_missing\": " << qs.age_missing
     << ",\n  \"live_records_peak\": " << qs.live_records_peak << ",\n  \"did_not_land\": " << rs.errors()
     << ",\n  \"live_at_end\": " << rs.live_orders << ",\n  \"books_not_empty\": " << books_not_empty
     << ",\n  \"record_version\": " << itch::kQueueRecordVersion << ",\n  \"record_bytes\": "
     << sizeof(itch::QueueRecord) << ",\n  \"output_bytes\": " << bin_bytes << ",\n  \"seconds\": " << secs
     << ",\n  \"pass1_seconds\": " << pass1 << ",\n  \"peak_rss_bytes\": " << peak_rss_bytes()
     << ",\n  \"consistent\": " << (ok ? "true" : "false") << "\n}\n";
  std::ofstream(out / "summary.json") << js.str();
  return ok ? 0 : 1;
}

}  // namespace

int main(int argc, char** argv) {
  if (argc < 2) {
    std::cerr << "usage: itch_queue <file[.gz]> --out DIR [--top N] [--book opt|map]\n";
    return 2;
  }
  std::string out, book = "opt";
  std::size_t top_n = 500;
  for (int i = 2; i + 1 < argc; i += 2) {
    if (std::strcmp(argv[i], "--out") == 0) {
      out = argv[i + 1];
    } else if (std::strcmp(argv[i], "--top") == 0) {
      char* end = nullptr;
      top_n = std::strtoul(argv[i + 1], &end, 10);
      if (end == argv[i + 1] || *end != '\0' || top_n == 0) {
        std::cerr << "itch_queue: --top needs a positive number\n";
        return 2;
      }
    } else if (std::strcmp(argv[i], "--book") == 0) {
      book = argv[i + 1];
    } else {
      std::cerr << "itch_queue: unknown option " << argv[i] << "\n";
      return 2;
    }
  }
  if (out.empty() || (book != "opt" && book != "map")) {
    std::cerr << "itch_queue: --out DIR is required; --book must be opt or map\n";
    return 2;
  }
  try {
    fs::create_directories(out);
    if (book == "map") {
      return run<MapOrderBook>(argv[1], out, top_n, "MapOrderBook", [] { return std::make_unique<MapOrderBook>(); });
    }
    return run<OrderBook>(argv[1], out, top_n, "OrderBook", [] { return std::make_unique<OrderBook>(); });
  } catch (const std::exception& e) {
    std::cerr << "itch_queue: " << e.what() << "\n";
    return 2;
  }
}
