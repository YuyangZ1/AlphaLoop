#pragma once

// Replaying an ITCH day on several threads: the books split by instrument.
//
// Every book message (A F E C X D U) names its instrument's locate code, and a
// message changes only that instrument's book. So the books can be split into
// shards, each shard a set of locate codes with its own itch::Replay, and the
// shards applied on separate threads with nothing shared between them. Inside
// a shard the messages keep the feed's order, so every book goes through the
// same states as in a single-threaded replay; only the interleaving between
// instruments changes, and no book can see it.
//
// The one result that depends on that interleaving is the peak of live orders
// over all books at the same instant (ReplayStats::peak_live_orders). Each
// shard keeps its own; a sum of them is not the day's peak, so summed stats
// leave the peak fields at zero.
//
// Pieces:
//  - ShardPlan: which shard each locate code goes to. round_robin() is
//    locate % shards; balanced() spreads the instruments by message count
//    (largest first, each to the least-loaded shard).
//  - BookTrace: a hash, per instrument, of the top of its book after every
//    message. Two replays that agree on every trace put every book through the
//    same top-of-book states in the same order; this is how a sharded replay
//    is checked against the single-threaded one.
//  - ShardedReplay: the shards. apply_parallel() applies a batch of routed
//    messages with one thread per shard and returns when all are done.
//  - ShardPipeline: a handler for itch::StreamParser. The caller decodes;
//    one worker thread per shard applies, fed through bounded queues, so
//    decoding and the books run at the same time.

#include <algorithm>
#include <chrono>
#include <condition_variable>
#include <cstddef>
#include <cstdint>
#include <deque>
#include <limits>
#include <memory>
#include <mutex>
#include <optional>
#include <stdexcept>
#include <thread>
#include <utility>
#include <variant>
#include <vector>

#include "alphaloop/itch.hpp"
#include "alphaloop/itch_replay.hpp"
#include "alphaloop/types.hpp"

namespace alphaloop::itch {

constexpr std::size_t kLocates = 65'536;

// The messages that change a book.
using BookEvent = std::variant<AddOrder, OrderExecuted, OrderExecutedWithPrice, OrderCancel, OrderDelete, OrderReplace>;

inline std::uint16_t locate_of(const BookEvent& e) {
  return std::visit([](const auto& m) { return m.h.locate; }, e);
}

// ---- Shard plan ---------------------------------------------------------------

struct ShardPlan {
  std::size_t shards = 1;
  std::vector<std::uint16_t> shard_of = std::vector<std::uint16_t>(kLocates, 0);

  // Locate code % shards.
  static ShardPlan round_robin(std::size_t shards) {
    check(shards);
    ShardPlan p;
    p.shards = shards;
    for (std::size_t l = 0; l < kLocates; ++l) p.shard_of[l] = static_cast<std::uint16_t>(l % shards);
    return p;
  }

  // Instruments by message count, largest first, each to the shard with the
  // fewest messages so far (ties: lowest locate, lowest shard). Locate codes
  // with no messages are spread as in round_robin. `messages` has one count
  // per locate code.
  static ShardPlan balanced(const std::vector<std::uint64_t>& messages, std::size_t shards) {
    check(shards);
    if (messages.size() != kLocates) throw std::invalid_argument("one message count per locate code");
    ShardPlan p = round_robin(shards);
    std::vector<std::uint32_t> order;
    for (std::uint32_t l = 0; l < kLocates; ++l) {
      if (messages[l] > 0) order.push_back(l);
    }
    std::stable_sort(order.begin(), order.end(),
                     [&](std::uint32_t a, std::uint32_t b) { return messages[a] > messages[b]; });
    std::vector<std::uint64_t> load(shards, 0);
    for (std::uint32_t l : order) {
      const auto s = static_cast<std::size_t>(std::min_element(load.begin(), load.end()) - load.begin());
      p.shard_of[l] = static_cast<std::uint16_t>(s);
      load[s] += messages[l];
    }
    return p;
  }

  // Messages per shard under this plan.
  std::vector<std::uint64_t> load(const std::vector<std::uint64_t>& messages) const {
    std::vector<std::uint64_t> out(shards, 0);
    for (std::size_t l = 0; l < kLocates && l < messages.size(); ++l) out[shard_of[l]] += messages[l];
    return out;
  }

 private:
  static void check(std::size_t shards) {
    if (shards < 1 || shards > 256) throw std::invalid_argument("shards must be 1 to 256");
  }
};

// ---- Top-of-book trace ------------------------------------------------------------

class BookTrace {
 public:
  static constexpr std::uint64_t kSeed = 0x6a09e667f3bcc909ULL;

  // Fold the top of `book` (nullptr: no book yet) into its instrument's hash.
  template <class Book>
  void record(std::uint16_t locate, const Book* book) {
    std::uint64_t h = hash_[locate];
    if (book == nullptr) {
      h = fold(h, 0);
    } else {
      const std::optional<Price> bid = book->best_bid();
      const std::optional<Price> ask = book->best_ask();
      h = fold(h, bid ? static_cast<std::uint64_t>(*bid) : kNone);
      h = fold(h, bid ? book->volume_at(Side::Buy, *bid) : 0);
      h = fold(h, ask ? static_cast<std::uint64_t>(*ask) : kNone);
      h = fold(h, ask ? book->volume_at(Side::Sell, *ask) : 0);
      h = fold(h, book->order_count());
    }
    hash_[locate] = h;
    ++count_[locate];
  }

  std::uint64_t hash(std::uint16_t locate) const { return hash_[locate]; }
  std::uint64_t count(std::uint16_t locate) const { return count_[locate]; }

 private:
  static constexpr std::uint64_t kNone = std::numeric_limits<std::uint64_t>::max();
  // splitmix64's finalizer over the running hash and the next value.
  static std::uint64_t fold(std::uint64_t h, std::uint64_t v) {
    std::uint64_t z = h + 0x9e3779b97f4a7c15ULL + v;
    z = (z ^ (z >> 30)) * 0xbf58476d1ce4e5b9ULL;
    z = (z ^ (z >> 27)) * 0x94d049bb133111ebULL;
    return z ^ (z >> 31);
  }

  std::vector<std::uint64_t> hash_ = std::vector<std::uint64_t>(kLocates, kSeed);
  std::vector<std::uint64_t> count_ = std::vector<std::uint64_t>(kLocates, 0);
};

// Apply one book message to a replay, and to a trace if there is one.
template <class Book>
void apply_event(Replay<Book>& replay, BookTrace* trace, const BookEvent& e) {
  std::visit(
      [&](const auto& m) {
        replay.on(m);
        if (trace != nullptr) trace->record(m.h.locate, replay.book(m.h.locate));
      },
      e);
}

// Summed counts of several replays; the peak fields stay zero (see the top).
inline void add_counts(ReplayStats& into, const ReplayStats& s) {
  into.adds += s.adds;
  into.executions += s.executions;
  into.executions_at_price += s.executions_at_price;
  into.cancels += s.cancels;
  into.deletes += s.deletes;
  into.replaces += s.replaces;
  into.replaces_in_place += s.replaces_in_place;
  into.shares_executed += s.shares_executed;
  into.shares_cancelled += s.shares_cancelled;
  into.add_rejected += s.add_rejected;
  into.bad_side += s.bad_side;
  into.unknown_order += s.unknown_order;
  into.short_reduce += s.short_reduce;
  into.replace_rejected += s.replace_rejected;
  into.live_orders += s.live_orders;
}

// ---- Sharded replay ---------------------------------------------------------------

template <class Book>
class ShardedReplay {
 public:
  using MakeBook = typename Replay<Book>::MakeBook;

  struct Shard {
    std::unique_ptr<Replay<Book>> replay;
    std::unique_ptr<BookTrace> trace;  // null unless traced
    std::uint64_t events = 0;
    std::uint64_t busy_ns = 0;  // time spent applying, on the shard's thread

    void apply(const std::vector<BookEvent>& batch) {
      const auto t0 = std::chrono::steady_clock::now();
      if (trace) {
        for (const BookEvent& e : batch) apply_event(*replay, trace.get(), e);
      } else {
        for (const BookEvent& e : batch) apply_event(*replay, static_cast<BookTrace*>(nullptr), e);
      }
      const auto t1 = std::chrono::steady_clock::now();
      busy_ns += static_cast<std::uint64_t>(std::chrono::duration_cast<std::chrono::nanoseconds>(t1 - t0).count());
      events += batch.size();
    }
  };

  explicit ShardedReplay(ShardPlan plan, MakeBook make = [] { return std::make_unique<Book>(); },
                         bool traced = false, ReplacePriority replace_priority = ReplacePriority::ToBack)
      : plan_(std::move(plan)), shards_(plan_.shards) {
    for (Shard& s : shards_) {
      s.replay = std::make_unique<Replay<Book>>(make, replace_priority);
      if (traced) s.trace = std::make_unique<BookTrace>();
    }
  }

  std::size_t shard_count() const { return shards_.size(); }
  std::size_t shard_of(std::uint16_t locate) const { return plan_.shard_of[locate]; }
  const ShardPlan& plan() const { return plan_; }
  Shard& shard(std::size_t i) { return shards_[i]; }
  const Shard& shard(std::size_t i) const { return shards_[i]; }

  // Route and apply one message on the calling thread.
  void apply(const BookEvent& e) {
    Shard& s = shards_[shard_of(locate_of(e))];
    apply_event(*s.replay, s.trace.get(), e);
    ++s.events;
  }

  // Apply per_shard[i] to shard i, one thread per shard (shard 0 on the
  // calling thread), and return when every shard is done. Each batch must
  // hold only messages routed to its shard.
  void apply_parallel(const std::vector<std::vector<BookEvent>>& per_shard) {
    if (per_shard.size() != shards_.size()) throw std::invalid_argument("one batch per shard");
    std::vector<std::thread> threads;
    threads.reserve(shards_.size() - 1);
    for (std::size_t i = 1; i < shards_.size(); ++i) {
      threads.emplace_back([this, &per_shard, i] { shards_[i].apply(per_shard[i]); });
    }
    shards_[0].apply(per_shard[0]);
    for (std::thread& t : threads) t.join();
  }

  // ---- Results (read once no thread is applying) ----------------------------------

  ReplayStats stats() const {
    ReplayStats out;
    for (const Shard& s : shards_) add_counts(out, s.replay->stats());
    return out;
  }
  const Book* book(std::uint16_t locate) const { return shards_[shard_of(locate)].replay->book(locate); }
  std::size_t book_count() const {
    std::size_t n = 0;
    for (const Shard& s : shards_) n += s.replay->book_count();
    return n;
  }
  std::uint64_t orders_on_books() const {
    std::uint64_t n = 0;
    for (const Shard& s : shards_) n += s.replay->orders_on_books();
    return n;
  }
  // The trace hash and message count of one instrument, from its shard.
  std::uint64_t trace_hash(std::uint16_t locate) const { return shards_[shard_of(locate)].trace->hash(locate); }
  std::uint64_t trace_count(std::uint16_t locate) const { return shards_[shard_of(locate)].trace->count(locate); }

 private:
  ShardPlan plan_;
  std::vector<Shard> shards_;
};

// ---- Pipeline: decode on the caller's thread, books on worker threads ----------

// A bounded queue of batches between one producer and one consumer. push
// blocks while the queue is full; pop blocks while it is empty and returns
// false once it is closed and drained.
class BatchQueue {
 public:
  explicit BatchQueue(std::size_t capacity) : capacity_(capacity) {
    if (capacity == 0) throw std::invalid_argument("queue capacity must be positive");
  }
  void push(std::vector<BookEvent>&& batch) {
    std::unique_lock<std::mutex> lock(mu_);
    not_full_.wait(lock, [&] { return q_.size() < capacity_; });
    q_.push_back(std::move(batch));
    lock.unlock();
    not_empty_.notify_one();
  }
  bool pop(std::vector<BookEvent>& out) {
    std::unique_lock<std::mutex> lock(mu_);
    not_empty_.wait(lock, [&] { return !q_.empty() || closed_; });
    if (q_.empty()) return false;
    out = std::move(q_.front());
    q_.pop_front();
    lock.unlock();
    not_full_.notify_one();
    return true;
  }
  // Without waiting: false, and nothing changes, if full (try_push) or
  // empty (try_pop).
  bool try_push(std::vector<BookEvent>&& batch) {
    {
      std::lock_guard<std::mutex> lock(mu_);
      if (q_.size() >= capacity_) return false;
      q_.push_back(std::move(batch));
    }
    not_empty_.notify_one();
    return true;
  }
  bool try_pop(std::vector<BookEvent>& out) {
    {
      std::lock_guard<std::mutex> lock(mu_);
      if (q_.empty()) return false;
      out = std::move(q_.front());
      q_.pop_front();
    }
    not_full_.notify_one();
    return true;
  }
  void close() {
    {
      std::lock_guard<std::mutex> lock(mu_);
      closed_ = true;
    }
    not_empty_.notify_all();
  }

 private:
  std::size_t capacity_;
  std::mutex mu_;
  std::condition_variable not_empty_, not_full_;
  std::deque<std::vector<BookEvent>> q_;
  bool closed_ = false;
};

template <class Book>
class ShardPipeline {
 public:
  // `batch_events`: messages per batch handed to a worker; `queue_batches`:
  // batches a worker's queue holds before the decoder waits for it. A worker
  // hands each applied batch back, emptied, through a second queue, and the
  // decoder fills it again: the batches' memory is allocated once, not once
  // per batch.
  ShardPipeline(ShardedReplay<Book>& replay, std::size_t batch_events = 65'536, std::size_t queue_batches = 8)
      : replay_(replay), batch_events_(batch_events), pending_(replay.shard_count()) {
    if (batch_events == 0) throw std::invalid_argument("batch_events must be positive");
    for (std::size_t i = 0; i < replay.shard_count(); ++i) {
      queues_.push_back(std::make_unique<BatchQueue>(queue_batches));
      spare_.push_back(std::make_unique<BatchQueue>(queue_batches + 2));
      pending_[i].reserve(batch_events_);
    }
    for (std::size_t i = 0; i < replay.shard_count(); ++i) {
      workers_.emplace_back([this, i] {
        std::vector<BookEvent> batch;
        while (queues_[i]->pop(batch)) {
          replay_.shard(i).apply(batch);
          batch.clear();
          spare_[i]->try_push(std::move(batch));
          batch = std::vector<BookEvent>();
        }
      });
    }
  }
  ShardPipeline(const ShardPipeline&) = delete;
  ShardPipeline& operator=(const ShardPipeline&) = delete;
  ~ShardPipeline() { finish(); }

  // ---- Handler interface ---------------------------------------------------------
  void on(const AddOrder& m) { route(m); }
  void on(const OrderExecuted& m) { route(m); }
  void on(const OrderExecutedWithPrice& m) { route(m); }
  void on(const OrderCancel& m) { route(m); }
  void on(const OrderDelete& m) { route(m); }
  void on(const OrderReplace& m) { route(m); }
  template <class T>
  void on(const T&) {}
  void on_other(const Header&) {}

  // Hand over what is pending, let the workers drain their queues, and join
  // them. The replay's results are complete when this returns.
  void finish() {
    if (finished_) return;
    finished_ = true;
    for (std::size_t i = 0; i < pending_.size(); ++i) {
      if (!pending_[i].empty()) queues_[i]->push(std::move(pending_[i]));
      queues_[i]->close();
    }
    for (std::thread& t : workers_) t.join();
  }

 private:
  template <class M>
  void route(const M& m) {
    const std::size_t s = replay_.shard_of(m.h.locate);
    std::vector<BookEvent>& p = pending_[s];
    p.emplace_back(m);
    if (p.size() >= batch_events_) {
      queues_[s]->push(std::move(p));
      p = std::vector<BookEvent>();
      if (!spare_[s]->try_pop(p)) p.reserve(batch_events_);
    }
  }

  ShardedReplay<Book>& replay_;
  std::size_t batch_events_;
  std::vector<std::vector<BookEvent>> pending_;
  std::vector<std::unique_ptr<BatchQueue>> queues_;
  std::vector<std::unique_ptr<BatchQueue>> spare_;  // emptied batches, back to the decoder
  std::vector<std::thread> workers_;
  bool finished_ = false;
};

}  // namespace alphaloop::itch
