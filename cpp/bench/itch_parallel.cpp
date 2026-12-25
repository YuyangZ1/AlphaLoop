// itch_parallel: replay a real ITCH day with the books split across threads
// by instrument (itch_sharded.hpp), and time it.
//
//   itch_parallel <file[.gz]> --write-counts counts.txt
//   itch_parallel <file[.gz]> --mode serial|books|pipeline [--threads N]
//                 [--plan balanced|rr] [--counts counts.txt] [--book opt|map]
//                 [--verify] [--chunk EVENTS] [--batch EVENTS] [--json out.json]
//
// Modes (see docs/cpp/BENCHMARKS.md, "On several cores"):
//  - --write-counts: one pass that counts book messages per locate code, for a
//    balanced plan. Counts only; nothing order-level is written.
//  - serial: the whole day on one thread, read, decode and books, with no
//    queues or copies: the baseline for the pipeline.
//  - books: as itch_bench, the day is read and decoded in chunks, untimed;
//    each chunk's messages are routed to their shards as they are decoded,
//    and only applying them is timed, one thread per shard. --threads 1 runs
//    the same code on one thread: the baseline for this mode.
//  - pipeline: the whole day; this thread reads and decodes, --threads worker
//    threads apply (one shard each), fed in batches through bounded queues.
//  - --verify: also replay the day on one thread, in the feed's order, with a
//    trace of every book's top after every message, and compare every
//    instrument's trace, final depth and the summed counts. Times from a
//    verify run are not used: the reference replay runs alongside.
// Every run checks the replay as itch_bench does: every message lands and
// every book is empty at the end.

#include <sys/resource.h>

#include <algorithm>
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
#include <vector>

#include "alphaloop/itch.hpp"
#include "alphaloop/itch_file.hpp"
#include "alphaloop/itch_replay.hpp"
#include "alphaloop/itch_sharded.hpp"
#include "alphaloop/map_order_book.hpp"
#include "alphaloop/order_book.hpp"

namespace itch = alphaloop::itch;
using alphaloop::MapOrderBook;
using alphaloop::OrderBook;
using alphaloop::Side;
using Clock = std::chrono::steady_clock;

namespace {

double seconds_since(Clock::time_point t0) { return std::chrono::duration<double>(Clock::now() - t0).count(); }

std::uint64_t peak_rss_bytes() {
  rusage ru{};
  getrusage(RUSAGE_SELF, &ru);
#ifdef __APPLE__
  return static_cast<std::uint64_t>(ru.ru_maxrss);
#else
  return static_cast<std::uint64_t>(ru.ru_maxrss) * 1024;
#endif
}

// ---- Counts per locate code ------------------------------------------------------

struct Counter {
  std::vector<std::uint64_t> n = std::vector<std::uint64_t>(itch::kLocates, 0);
  void on(const itch::AddOrder& m) { ++n[m.h.locate]; }
  void on(const itch::OrderExecuted& m) { ++n[m.h.locate]; }
  void on(const itch::OrderExecutedWithPrice& m) { ++n[m.h.locate]; }
  void on(const itch::OrderCancel& m) { ++n[m.h.locate]; }
  void on(const itch::OrderDelete& m) { ++n[m.h.locate]; }
  void on(const itch::OrderReplace& m) { ++n[m.h.locate]; }
  template <class T>
  void on(const T&) {}
  void on_other(const itch::Header&) {}
};

int write_counts(const std::string& path, const std::string& out) {
  Counter c;
  itch::StreamParser parser;
  itch::read_stream(path, [&](const std::uint8_t* d, std::size_t n) { parser.feed(d, n, c); });
  parser.finish();
  std::ofstream f(out);
  std::uint64_t total = 0, instruments = 0;
  for (std::size_t l = 0; l < itch::kLocates; ++l) {
    if (c.n[l] == 0) continue;
    f << l << " " << c.n[l] << "\n";
    total += c.n[l];
    ++instruments;
  }
  std::printf("%llu book messages over %llu instruments written to %s\n", (unsigned long long)total,
              (unsigned long long)instruments, out.c_str());
  return f ? 0 : 2;
}

std::vector<std::uint64_t> read_counts(const std::string& path) {
  std::ifstream f(path);
  if (!f) throw std::runtime_error("cannot open " + path);
  std::vector<std::uint64_t> n(itch::kLocates, 0);
  std::size_t locate;
  std::uint64_t count;
  while (f >> locate >> count) {
    if (locate >= itch::kLocates) throw std::runtime_error("bad locate code in " + path);
    n[locate] = count;
  }
  return n;
}

// ---- Options -----------------------------------------------------------------------

struct Options {
  std::string path, mode = "books", plan = "balanced", counts, book = "opt", json;
  std::size_t threads = 1, chunk = 2'000'000, batch = 65'536, queue = 8;
  bool verify = false;
};

// ---- Results -----------------------------------------------------------------------

struct Result {
  std::string mode, book, plan;
  std::size_t threads = 0;
  std::uint64_t events = 0;
  double wall = 0;          // whole run
  double book_seconds = 0;  // books mode: the timed parallel applies
  std::vector<std::uint64_t> shard_events;
  std::vector<double> shard_busy;  // seconds each shard spent applying
  itch::ReplayStats stats;
  std::size_t books = 0;
  std::uint64_t books_not_empty = 0;
  bool consistent = false;
  int verified = -1;  // -1 not run, 0 mismatch, 1 every instrument matches
  std::uint64_t verify_mismatches = 0;
};

// Compare every instrument of a sharded replay with the single-threaded
// reference: trace, message count, final depth; and the summed counts.
template <class Book>
std::uint64_t compare(const itch::ShardedReplay<Book>& got, const itch::Replay<Book>& want,
                      const itch::BookTrace& trace) {
  std::uint64_t bad = 0;
  for (std::size_t l = 0; l < itch::kLocates; ++l) {
    const auto loc = static_cast<std::uint16_t>(l);
    const Book* g = got.book(loc);
    const Book* w = want.book(loc);
    bool same = got.trace_hash(loc) == trace.hash(loc) && got.trace_count(loc) == trace.count(loc) &&
                (g == nullptr) == (w == nullptr);
    if (same && w != nullptr) {
      same = g->depth(Side::Buy, 1u << 20) == w->depth(Side::Buy, 1u << 20) &&
             g->depth(Side::Sell, 1u << 20) == w->depth(Side::Sell, 1u << 20);
    }
    bad += !same;
  }
  const itch::ReplayStats a = got.stats();
  itch::ReplayStats b;
  itch::add_counts(b, want.stats());
  const bool counts = a.adds == b.adds && a.executions == b.executions && a.executions_at_price == b.executions_at_price &&
                      a.cancels == b.cancels && a.deletes == b.deletes && a.replaces == b.replaces &&
                      a.replaces_in_place == b.replaces_in_place && a.shares_executed == b.shares_executed &&
                      a.shares_cancelled == b.shares_cancelled && a.errors() == b.errors() &&
                      a.live_orders == b.live_orders;
  return bad + !counts;
}

template <class Book>
void finish_result(Result& r, const itch::ShardedReplay<Book>& sharded) {
  r.stats = sharded.stats();
  r.books = sharded.book_count();
  for (std::size_t i = 0; i < sharded.shard_count(); ++i) {
    const auto& s = sharded.shard(i);
    r.shard_events.push_back(s.events);
    r.shard_busy.push_back(static_cast<double>(s.busy_ns) / 1e9);
    r.events += s.events;
    s.replay->for_each_book([&](std::uint16_t, const Book& b) { r.books_not_empty += b.order_count() != 0; });
  }
  r.consistent = r.stats.errors() == 0 && r.stats.live_orders == 0 && r.books_not_empty == 0;
}

// ---- serial: the whole day on one thread ---------------------------------------------

template <class Book>
Result run_serial(const Options& o, typename itch::Replay<Book>::MakeBook make) {
  Result r;
  itch::Replay<Book> replay(std::move(make));
  const auto t0 = Clock::now();
  itch::StreamParser parser;
  itch::read_stream(o.path, [&](const std::uint8_t* d, std::size_t n) { parser.feed(d, n, replay); });
  parser.finish();
  r.wall = seconds_since(t0);
  const auto& s = replay.stats();
  itch::add_counts(r.stats, s);
  r.events = s.adds + s.executions + s.executions_at_price + s.cancels + s.deletes + s.replaces + s.errors();
  r.books = replay.book_count();
  replay.for_each_book([&](std::uint16_t, const Book& b) { r.books_not_empty += b.order_count() != 0; });
  r.consistent = s.errors() == 0 && s.live_orders == 0 && r.books_not_empty == 0;
  r.threads = 1;
  return r;
}

// ---- books: chunks decoded untimed, applied in parallel, timed ---------------------------

// Routes a chunk's book messages to their shards as they are decoded; with a
// reference, also keeps them in the feed's order.
struct Router {
  const itch::ShardPlan* plan;
  std::vector<std::vector<itch::BookEvent>>* per_shard;
  std::vector<itch::BookEvent>* in_order;  // null unless verifying
  std::size_t* count;
  template <class M>
  void route(const M& m) {
    (*per_shard)[plan->shard_of[m.h.locate]].emplace_back(m);
    if (in_order) in_order->emplace_back(m);
    ++*count;
  }
  void on(const itch::AddOrder& m) { route(m); }
  void on(const itch::OrderExecuted& m) { route(m); }
  void on(const itch::OrderExecutedWithPrice& m) { route(m); }
  void on(const itch::OrderCancel& m) { route(m); }
  void on(const itch::OrderDelete& m) { route(m); }
  void on(const itch::OrderReplace& m) { route(m); }
  template <class T>
  void on(const T&) {}
  void on_other(const itch::Header&) {}
};

template <class Book>
Result run_books(const Options& o, const itch::ShardPlan& plan, typename itch::Replay<Book>::MakeBook make) {
  Result r;
  r.threads = plan.shards;
  itch::ShardedReplay<Book> sharded(plan, make, o.verify);
  std::unique_ptr<itch::Replay<Book>> ref;
  std::unique_ptr<itch::BookTrace> trace;
  if (o.verify) {
    ref = std::make_unique<itch::Replay<Book>>(make);
    trace = std::make_unique<itch::BookTrace>();
  }
  std::vector<std::vector<itch::BookEvent>> per_shard(plan.shards);
  for (auto& v : per_shard) v.reserve(o.chunk / plan.shards + 1024);
  std::vector<itch::BookEvent> in_order;
  std::size_t pending = 0;
  Router router{&plan, &per_shard, o.verify ? &in_order : nullptr, &pending};
  std::uint64_t book_ns = 0;

  auto flush = [&] {
    if (pending == 0) return;
    if (ref) {
      for (const auto& e : in_order) itch::apply_event(*ref, trace.get(), e);
      in_order.clear();
    }
    const auto t0 = Clock::now();
    sharded.apply_parallel(per_shard);
    book_ns += static_cast<std::uint64_t>(std::chrono::duration_cast<std::chrono::nanoseconds>(Clock::now() - t0).count());
    for (auto& v : per_shard) v.clear();
    pending = 0;
  };

  const auto wall0 = Clock::now();
  itch::StreamParser parser;
  itch::read_stream(o.path, [&](const std::uint8_t* d, std::size_t n) {
    parser.feed(d, n, router);
    if (pending >= o.chunk) flush();
  });
  parser.finish();
  flush();
  r.wall = seconds_since(wall0);
  r.book_seconds = static_cast<double>(book_ns) / 1e9;
  finish_result(r, sharded);
  if (ref) {
    r.verify_mismatches = compare(sharded, *ref, *trace);
    r.verified = r.verify_mismatches == 0;
  }
  return r;
}

// ---- pipeline: decode here, books on worker threads ---------------------------------------

template <class Book>
struct WithReference {
  itch::ShardPipeline<Book>* pipe;
  itch::Replay<Book>* ref;
  itch::BookTrace* trace;
  template <class M>
  void both(const M& m) {
    pipe->on(m);
    ref->on(m);
    trace->record(m.h.locate, ref->book(m.h.locate));
  }
  void on(const itch::AddOrder& m) { both(m); }
  void on(const itch::OrderExecuted& m) { both(m); }
  void on(const itch::OrderExecutedWithPrice& m) { both(m); }
  void on(const itch::OrderCancel& m) { both(m); }
  void on(const itch::OrderDelete& m) { both(m); }
  void on(const itch::OrderReplace& m) { both(m); }
  template <class T>
  void on(const T&) {}
  void on_other(const itch::Header&) {}
};

template <class Book>
Result run_pipeline(const Options& o, const itch::ShardPlan& plan, typename itch::Replay<Book>::MakeBook make) {
  Result r;
  r.threads = plan.shards;
  itch::ShardedReplay<Book> sharded(plan, make, o.verify);
  std::unique_ptr<itch::Replay<Book>> ref;
  std::unique_ptr<itch::BookTrace> trace;
  if (o.verify) {
    ref = std::make_unique<itch::Replay<Book>>(make);
    trace = std::make_unique<itch::BookTrace>();
  }
  const auto t0 = Clock::now();
  {
    itch::ShardPipeline<Book> pipe(sharded, o.batch, o.queue);
    itch::StreamParser parser;
    if (ref) {
      WithReference<Book> h{&pipe, ref.get(), trace.get()};
      itch::read_stream(o.path, [&](const std::uint8_t* d, std::size_t n) { parser.feed(d, n, h); });
    } else {
      itch::read_stream(o.path, [&](const std::uint8_t* d, std::size_t n) { parser.feed(d, n, pipe); });
    }
    parser.finish();
    pipe.finish();
  }
  r.wall = seconds_since(t0);
  finish_result(r, sharded);
  if (ref) {
    r.verify_mismatches = compare(sharded, *ref, *trace);
    r.verified = r.verify_mismatches == 0;
  }
  return r;
}

// ---- Report --------------------------------------------------------------------------------

void report(const Options& o, Result& r) {
  r.mode = o.mode;
  r.book = o.book == "map" ? "MapOrderBook" : "OrderBook";
  r.plan = o.mode == "serial" ? "-" : o.plan;
  double busy_max = 0, busy_sum = 0;
  for (double b : r.shard_busy) {
    busy_max = std::max(busy_max, b);
    busy_sum += b;
  }
  const double busy_mean = r.shard_busy.empty() ? 0 : busy_sum / static_cast<double>(r.shard_busy.size());
  std::printf("mode: %s; book: %s; threads: %zu%s; plan: %s%s\n", r.mode.c_str(), r.book.c_str(), r.threads,
              r.mode == "pipeline" ? " workers + the decoding thread" : "", r.plan.c_str(),
              o.verify ? "; verify run (times not used)" : "");
  std::printf("events: %llu; books: %zu\n", (unsigned long long)r.events, r.books);
  if (r.mode == "books") {
    std::printf("books alone: %.2f s, %.2f M events/s; whole run %.1f s\n", r.book_seconds,
                static_cast<double>(r.events) / r.book_seconds / 1e6, r.wall);
  } else {
    std::printf("whole run: %.2f s, %.2f M events/s\n", r.wall, static_cast<double>(r.events) / r.wall / 1e6);
  }
  if (!r.shard_busy.empty()) {
    std::printf("per shard (events, busy s):");
    for (std::size_t i = 0; i < r.shard_busy.size(); ++i) {
      std::printf(" [%llu, %.2f]", (unsigned long long)r.shard_events[i], r.shard_busy[i]);
    }
    std::printf("\nbusiest shard / mean: %.3f\n", busy_mean > 0 ? busy_max / busy_mean : 0.0);
  }
  std::printf("peak memory %.0f MB\n", static_cast<double>(peak_rss_bytes()) / 1e6);
  std::printf("result: %s\n", r.consistent ? "consistent" : "NOT CONSISTENT");
  if (r.verified >= 0) {
    std::printf("verify: %s\n", r.verified ? "every instrument matches the single-threaded replay"
                                           : ("MISMATCH (" + std::to_string(r.verify_mismatches) + ")").c_str());
  }

  if (o.json.empty()) return;
  std::ostringstream js;
  js << "{\n  \"mode\": \"" << r.mode << "\",\n  \"book\": \"" << r.book << "\",\n  \"plan\": \"" << r.plan
     << "\",\n  \"threads\": " << r.threads << ",\n  \"verify_run\": " << (o.verify ? "true" : "false")
     << ",\n  \"events\": " << r.events << ",\n  \"books\": " << r.books << ",\n  \"wall_seconds\": " << r.wall
     << ",\n  \"book_seconds\": " << r.book_seconds << ",\n  \"shard_events\": [";
  for (std::size_t i = 0; i < r.shard_events.size(); ++i) js << (i ? ", " : "") << r.shard_events[i];
  js << "],\n  \"shard_busy_seconds\": [";
  for (std::size_t i = 0; i < r.shard_busy.size(); ++i) js << (i ? ", " : "") << r.shard_busy[i];
  js << "],\n  \"peak_rss_bytes\": " << peak_rss_bytes() << ",\n  \"consistent\": " << (r.consistent ? "true" : "false");
  if (r.verified >= 0) js << ",\n  \"verified\": " << (r.verified ? "true" : "false");
  js << "\n}\n";
  std::ofstream(o.json) << js.str();
}

template <class Book>
int run(const Options& o, typename itch::Replay<Book>::MakeBook make) {
  Result r;
  if (o.mode == "serial") {
    r = run_serial<Book>(o, make);
  } else {
    const itch::ShardPlan plan = o.plan == "rr" ? itch::ShardPlan::round_robin(o.threads)
                                                : itch::ShardPlan::balanced(read_counts(o.counts), o.threads);
    r = o.mode == "books" ? run_books<Book>(o, plan, make) : run_pipeline<Book>(o, plan, make);
  }
  report(o, r);
  return r.consistent && r.verified != 0 ? 0 : 1;
}

}  // namespace

int main(int argc, char** argv) {
  const char* usage =
      "usage: itch_parallel <file[.gz]> --write-counts FILE\n"
      "       itch_parallel <file[.gz]> --mode serial|books|pipeline [--threads N] [--plan balanced|rr]\n"
      "                     [--counts FILE] [--book opt|map] [--verify] [--chunk EVENTS] [--batch EVENTS]\n"
      "                     [--queue BATCHES] [--json out.json]\n";
  if (argc < 3) {
    std::cerr << usage;
    return 2;
  }
  Options o;
  o.path = argv[1];
  std::string counts_out;
  auto number = [](const char* s, std::size_t& out) {
    char* end = nullptr;
    out = std::strtoul(s, &end, 10);
    return end != s && *end == '\0' && out > 0;
  };
  for (int i = 2; i < argc; ++i) {
    const std::string a = argv[i];
    const bool has = i + 1 < argc;
    if (a == "--verify") {
      o.verify = true;
    } else if (a == "--write-counts" && has) {
      counts_out = argv[++i];
    } else if (a == "--mode" && has) {
      o.mode = argv[++i];
    } else if (a == "--plan" && has) {
      o.plan = argv[++i];
    } else if (a == "--counts" && has) {
      o.counts = argv[++i];
    } else if (a == "--book" && has) {
      o.book = argv[++i];
    } else if (a == "--json" && has) {
      o.json = argv[++i];
    } else if ((a == "--threads" || a == "--chunk" || a == "--batch" || a == "--queue") && has) {
      std::size_t& field = a == "--threads" ? o.threads : a == "--chunk" ? o.chunk : a == "--batch" ? o.batch : o.queue;
      if (!number(argv[++i], field)) {
        std::cerr << "itch_parallel: " << a << " needs a positive number\n";
        return 2;
      }
    } else {
      std::cerr << "itch_parallel: unknown option " << a << "\n" << usage;
      return 2;
    }
  }
  try {
    if (!counts_out.empty()) return write_counts(o.path, counts_out);
    if (o.mode != "serial" && o.mode != "books" && o.mode != "pipeline") throw std::invalid_argument("bad --mode");
    if (o.plan != "balanced" && o.plan != "rr") throw std::invalid_argument("--plan must be balanced or rr");
    if (o.mode != "serial" && o.plan == "balanced" && o.counts.empty()) {
      throw std::invalid_argument("--plan balanced needs --counts (from --write-counts)");
    }
    if (o.mode == "serial" && o.verify) throw std::invalid_argument("--verify needs --mode books or pipeline");
    if (o.book == "map") return run<MapOrderBook>(o, [] { return std::make_unique<MapOrderBook>(); });
    if (o.book != "opt") throw std::invalid_argument("--book must be opt or map");
    return run<OrderBook>(o, [] { return std::make_unique<OrderBook>(); });
  } catch (const std::exception& e) {
    std::cerr << "itch_parallel: " << e.what() << "\n";
    return 2;
  }
}
