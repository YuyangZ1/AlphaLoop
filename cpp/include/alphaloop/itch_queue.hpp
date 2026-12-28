#pragma once

// The life of every order that joins the best price, for a study of queue
// position (D-026).
//
// Two passes over one ITCH day:
//   1. ExecutionCount counts each instrument's executions (E and C) during
//      market hours and notes when the market opened and closed (system
//      events Q and M), so the day's most active instruments can be chosen
//      and the study window set before the second pass.
//   2. QueueStudy<Book> replays the day (itch_replay.hpp) and, on the chosen
//      instruments, writes one QueueRecord per displayed limit order (A or F)
//      added inside the window at its side's best price or better: where it
//      joined (shares and orders ahead, their age, their size, how many were
//      attributed), how it ended (filled, cancelled, replaced, still open),
//      and the midpoint just before its first fill and 1, 10 and 60 seconds
//      after it.
//
// Every order on a chosen instrument is followed from its add, whenever that
// is, so the age of the orders ahead is known. A replace (U) gives the new
// reference the time of the replace, as it goes to the back of the queue;
// the replay therefore uses ReplacePriority::ToBack, the exchange's rule.
//
// Midpoints are in half levels: best bid plus best ask, both as book levels
// (itch::level_index; a cent above $1). A midpoint after a fill is the book's
// state at that time: it is resolved at the instrument's first message later
// than the target, before that message is applied, or at the market close
// for a target at or before it. A target after the close, or a book with one
// side empty, gives kNoMid.

#include <algorithm>
#include <array>
#include <climits>
#include <cstddef>
#include <cstdint>
#include <deque>
#include <functional>
#include <memory>
#include <optional>
#include <string>
#include <type_traits>
#include <unordered_map>
#include <utility>
#include <vector>

#include "alphaloop/itch.hpp"
#include "alphaloop/itch_replay.hpp"
#include "alphaloop/types.hpp"

namespace alphaloop::itch {

inline constexpr std::uint64_t kSecondNs = 1'000'000'000ULL;
inline constexpr std::uint64_t kMinuteNs = 60 * kSecondNs;
inline constexpr std::size_t kHorizons = 3;
inline constexpr std::array<std::uint64_t, kHorizons> kMarkoutHorizons{1 * kSecondNs, 10 * kSecondNs,
                                                                       60 * kSecondNs};
inline constexpr std::int32_t kNoPrice = INT32_MIN;
inline constexpr std::int32_t kNoMid = INT32_MIN;

// ---- Pass 1 ------------------------------------------------------------------------

class ExecutionCount {
 public:
  void on(const SystemEvent& m) {
    if (m.code == 'Q') {
      open_ = m.h.timestamp;
      market_ = true;
    } else if (m.code == 'M') {
      close_ = m.h.timestamp;
      market_ = false;
    }
  }
  void on(const StockDirectory& m) {
    symbols_[m.h.locate] = std::string(m.stock.view());
    issue_[m.h.locate] = m.issue_classification;
    etp_[m.h.locate] = m.etp;
  }
  void on(const OrderExecuted& m) {
    if (market_) ++counts_[m.h.locate];
  }
  void on(const OrderExecutedWithPrice& m) {
    if (market_) ++counts_[m.h.locate];
  }
  template <class T>
  void on(const T&) {}
  void on_other(const Header&) {}

  std::uint64_t count(std::uint16_t locate) const { return counts_[locate]; }
  const std::string& symbol(std::uint16_t locate) const { return symbols_[locate]; }
  // From the stock directory; '?' if the instrument had none.
  char issue_classification(std::uint16_t locate) const { return issue_[locate]; }
  char etp(std::uint16_t locate) const { return etp_[locate]; }
  std::optional<std::uint64_t> open() const { return open_; }
  std::optional<std::uint64_t> close() const { return close_; }

  // Up to n instruments with at least one execution, most executions first;
  // ties go to the lower locate code.
  std::vector<std::uint16_t> top(std::size_t n) const;

 private:
  std::vector<std::uint64_t> counts_ = std::vector<std::uint64_t>(65'536, 0);
  std::vector<std::string> symbols_ = std::vector<std::string>(65'536);
  std::vector<char> issue_ = std::vector<char>(65'536, '?');
  std::vector<char> etp_ = std::vector<char>(65'536, '?');
  std::optional<std::uint64_t> open_, close_;
  bool market_ = false;
};

inline std::vector<std::uint16_t> ExecutionCount::top(std::size_t n) const {
  std::vector<std::uint16_t> all;
  for (std::size_t i = 0; i < counts_.size(); ++i) {
    if (counts_[i] > 0) all.push_back(static_cast<std::uint16_t>(i));
  }
  const auto more = [this](std::uint16_t a, std::uint16_t b) {
    return counts_[a] != counts_[b] ? counts_[a] > counts_[b] : a < b;
  };
  if (all.size() > n) {
    std::partial_sort(all.begin(), all.begin() + static_cast<std::ptrdiff_t>(n), all.end(), more);
    all.resize(n);
  } else {
    std::sort(all.begin(), all.end(), more);
  }
  return all;
}

// ---- Pass 2 ------------------------------------------------------------------------

enum class Outcome : std::uint8_t {
  Open = 0,       // still resting when the day ended
  Filled = 1,     // its last shares were executed
  Cancelled = 2,  // deleted (D) or cancelled to zero (X), filled in part or not at all
  Replaced = 3,   // replaced (U): it lost its place
};

enum RecordFlag : std::uint8_t {
  kImproves = 1,         // set a new best price (or the side was empty): nothing ahead
  kAttributed = 2,       // added with a market participant id (F)
  kAgeMissing = 4,       // an order ahead had no known add time (never, on a whole day)
  kLockedOrCrossed = 8,  // its price reached the other side's best when added
};

// One order, as written to the study's output: 104 bytes, little-endian on the
// machines that run it, read by a fixed numpy dtype. Change the layout only
// with kQueueRecordVersion.
struct QueueRecord {
  std::uint64_t ref = 0;
  std::uint64_t add_time = 0;         // ns since midnight
  std::uint64_t end_time = 0;         // when it left the book; 0 if open
  std::uint64_t first_fill_time = 0;  // 0 if never filled
  std::int32_t price = 0;             // level
  std::int32_t own_best_before = kNoPrice;
  std::int32_t other_best = kNoPrice;  // the other side's best when added
  std::int32_t mid2_at_fill = kNoMid;  // just before the first fill
  std::array<std::int32_t, kHorizons> mid2_after{kNoMid, kNoMid, kNoMid};
  std::uint32_t shares = 0;
  std::uint32_t ahead_orders = 0;
  std::uint32_t ahead_shares = 0;
  std::uint32_t ahead_attributed_shares = 0;
  std::uint32_t filled_shares = 0;     // E and C
  std::uint32_t filled_at_price = 0;   // of them, C
  float ahead_mean_age_ms = 0;         // over orders ahead
  float ahead_weighted_age_ms = 0;     // over shares ahead
  std::uint16_t locate = 0;
  std::uint8_t side = 0;  // 0 buy, 1 sell
  std::uint8_t outcome = 0;
  std::uint8_t flags = 0;
  std::uint8_t pad[7] = {};
};
static_assert(sizeof(QueueRecord) == 104, "QueueRecord layout is read by a fixed dtype");
static_assert(std::is_standard_layout_v<QueueRecord>);
inline constexpr std::uint32_t kQueueRecordVersion = 1;

struct QueueStats {
  std::uint64_t adds_followed = 0;   // adds on chosen instruments, all day
  std::uint64_t adds_in_window = 0;  // of them, inside the window
  std::uint64_t records = 0;         // written
  std::array<std::uint64_t, 4> outcomes{};  // by Outcome
  std::uint64_t markouts = 0;          // horizons resolved to a midpoint
  std::uint64_t markouts_no_mid = 0;   // after the close, or a side empty
  std::uint64_t age_missing = 0;       // records with kAgeMissing
  std::uint64_t live_records_peak = 0;
};

template <class Book>
class QueueStudy {
 public:
  using MakeBook = typename Replay<Book>::MakeBook;
  using Sink = std::function<void(const QueueRecord&)>;

  QueueStudy(const std::vector<std::uint16_t>& instruments, std::uint64_t window_start, std::uint64_t window_end,
             Sink sink, MakeBook make = [] { return std::make_unique<Book>(); })
      : replay_(std::move(make), ReplacePriority::ToBack),
        start_(window_start),
        end_(window_end),
        sink_(std::move(sink)) {
    for (const auto l : instruments) chosen_[l] = true;
  }

  // ---- Handler interface -------------------------------------------------------

  void on(const SystemEvent& m) {
    if (m.code == 'M' && !closed_) close(m.h.timestamp);
    replay_.on(m);
  }

  void on(const AddOrder& m) {
    const std::uint16_t l = m.h.locate;
    if (!chosen_[l]) return replay_.on(m);
    resolve(l, m.h.timestamp);
    const Side side = m.side == 'S' ? Side::Sell : Side::Buy;
    std::optional<Price> own, other;
    if (const Book* b = replay_.book(l)) {
      own = side == Side::Buy ? b->best_bid() : b->best_ask();
      other = side == Side::Buy ? b->best_ask() : b->best_bid();
    }
    const std::uint64_t before = replay_.stats().adds;
    replay_.on(m);
    if (replay_.stats().adds == before) return;  // did not land; counted by the replay
    ++stats_.adds_followed;
    Meta meta{m.h.timestamp, kNone, m.attributed};
    const Price price = level_index(m.price);
    const bool in_window = m.h.timestamp >= start_ && m.h.timestamp < end_;
    if (in_window) ++stats_.adds_in_window;
    const bool at_best = !own || (side == Side::Buy ? price >= *own : price <= *own);
    if (in_window && at_best) meta.slot = open_record(m, side, price, own, other);
    meta_.emplace(m.ref, meta);
  }

  void on(const OrderExecuted& m) { executed(m, false); }
  void on(const OrderExecutedWithPrice& m) { executed(m, true); }

  void on(const OrderCancel& m) {
    if (!chosen_[m.h.locate]) return replay_.on(m);
    resolve(m.h.locate, m.h.timestamp);
    replay_.on(m);
    left_if_gone(m.h.locate, m.ref, m.h.timestamp, Outcome::Cancelled);
  }
  void on(const OrderDelete& m) {
    if (!chosen_[m.h.locate]) return replay_.on(m);
    resolve(m.h.locate, m.h.timestamp);
    replay_.on(m);
    left_if_gone(m.h.locate, m.ref, m.h.timestamp, Outcome::Cancelled);
  }
  void on(const OrderReplace& m) {
    const std::uint16_t l = m.h.locate;
    if (!chosen_[l]) return replay_.on(m);
    resolve(l, m.h.timestamp);
    bool attributed = false;
    if (const auto it = meta_.find(m.old_ref); it != meta_.end()) attributed = it->second.attributed;
    replay_.on(m);
    left_if_gone(l, m.old_ref, m.h.timestamp, Outcome::Replaced);
    const Book* b = replay_.book(l);
    if (b != nullptr && b->contains(m.new_ref) && meta_.find(m.new_ref) == meta_.end()) {
      meta_.emplace(m.new_ref, Meta{m.h.timestamp, kNone, attributed});
    }
  }

  template <class T>
  void on(const T& m) {
    replay_.on(m);
  }
  void on_other(const Header& h) { replay_.on_other(h); }

  // The end of the feed: midpoints still waiting get kNoMid, orders still
  // resting are written as Open.
  void finish() {
    if (!closed_) close(UINT64_MAX);
    for (auto& [ref, meta] : meta_) {
      if (meta.slot != kNone) release(meta.slot);
    }
    meta_.clear();
  }

  const QueueStats& stats() const { return stats_; }
  const ReplayStats& replay_stats() const { return replay_.stats(); }
  const Replay<Book>& replay() const { return replay_; }

 private:
  static constexpr std::uint32_t kNone = UINT32_MAX;

  struct Meta {
    std::uint64_t time;  // added, or replaced to
    std::uint32_t slot;  // its record, or kNone
    bool attributed;
  };
  struct Pending {
    std::uint64_t target;
    std::uint32_t slot;
  };
  struct Slot {
    QueueRecord rec;
    std::uint32_t holds = 0;  // 1 while resting, plus one per midpoint awaited
  };

  std::int32_t mid2(std::uint16_t l) const {
    const Book* b = replay_.book(l);
    if (b == nullptr) return kNoMid;
    const auto bid = b->best_bid();
    const auto ask = b->best_ask();
    if (!bid || !ask) return kNoMid;
    return static_cast<std::int32_t>(*bid + *ask);
  }

  std::uint32_t open_record(const AddOrder& m, Side side, Price price, std::optional<Price> own,
                            std::optional<Price> other) {
    std::uint32_t s;
    if (!free_.empty()) {
      s = free_.back();
      free_.pop_back();
    } else {
      s = static_cast<std::uint32_t>(slots_.size());
      slots_.emplace_back();
    }
    Slot& slot = slots_[s];
    slot = Slot{};
    slot.holds = 1;
    if (++live_records_ > stats_.live_records_peak) stats_.live_records_peak = live_records_;
    QueueRecord& r = slot.rec;
    r.ref = m.ref;
    r.add_time = m.h.timestamp;
    r.price = static_cast<std::int32_t>(price);
    r.own_best_before = own ? static_cast<std::int32_t>(*own) : kNoPrice;
    r.other_best = other ? static_cast<std::int32_t>(*other) : kNoPrice;
    r.shares = m.shares;
    r.locate = m.h.locate;
    r.side = side == Side::Buy ? 0 : 1;
    if (!own || price != *own) r.flags |= kImproves;
    if (m.attributed) r.flags |= kAttributed;
    if (other && (side == Side::Buy ? price >= *other : price <= *other)) r.flags |= kLockedOrCrossed;

    replay_.book(m.h.locate)->orders_ahead(m.ref, ahead_);
    double age_sum = 0, weighted_sum = 0;
    std::uint64_t shares = 0, attributed = 0;
    for (const auto& [id, left] : ahead_) {
      shares += left;
      const auto it = meta_.find(id);
      if (it == meta_.end()) {
        r.flags |= kAgeMissing;
        continue;
      }
      const double age_ms = static_cast<double>(m.h.timestamp - it->second.time) / 1e6;
      age_sum += age_ms;
      weighted_sum += age_ms * static_cast<double>(left);
      if (it->second.attributed) attributed += left;
    }
    if (r.flags & kAgeMissing) ++stats_.age_missing;
    r.ahead_orders = static_cast<std::uint32_t>(ahead_.size());
    r.ahead_shares = static_cast<std::uint32_t>(shares);
    r.ahead_attributed_shares = static_cast<std::uint32_t>(attributed);
    if (!ahead_.empty()) {
      r.ahead_mean_age_ms = static_cast<float>(age_sum / static_cast<double>(ahead_.size()));
      r.ahead_weighted_age_ms = static_cast<float>(weighted_sum / static_cast<double>(shares));
    }
    return s;
  }

  template <class Exec>
  void executed(const Exec& m, bool at_price) {
    const std::uint16_t l = m.h.locate;
    if (!chosen_[l]) return replay_.on(m);
    resolve(l, m.h.timestamp);
    const auto it = meta_.find(m.ref);
    if (it != meta_.end() && it->second.slot != kNone) {
      const std::uint32_t s = it->second.slot;
      QueueRecord& r = slots_[s].rec;
      if (r.first_fill_time == 0) {
        r.first_fill_time = m.h.timestamp;
        r.mid2_at_fill = mid2(l);
        for (std::size_t h = 0; h < kHorizons; ++h) {
          if (closed_) {
            ++stats_.markouts_no_mid;
            continue;
          }
          pending_[l][h].push_back(Pending{m.h.timestamp + kMarkoutHorizons[h], s});
          ++slots_[s].holds;
          if (!is_waiting_[l]) {
            is_waiting_[l] = true;
            waiting_.push_back(l);
          }
        }
      }
      r.filled_shares += m.shares;
      if (at_price) r.filled_at_price += m.shares;
    }
    replay_.on(m);
    left_if_gone(l, m.ref, m.h.timestamp, Outcome::Filled);
  }

  // After a message on `ref`: if the order is no longer on its book, close
  // its record with `outcome` and forget it.
  void left_if_gone(std::uint16_t l, std::uint64_t ref, std::uint64_t now, Outcome outcome) {
    const Book* b = replay_.book(l);
    if (b != nullptr && b->contains(ref)) return;
    const auto it = meta_.find(ref);
    if (it == meta_.end()) return;
    if (it->second.slot != kNone) {
      QueueRecord& r = slots_[it->second.slot].rec;
      r.end_time = now;
      r.outcome = static_cast<std::uint8_t>(outcome);
      release(it->second.slot);
    }
    meta_.erase(it);
  }

  // Midpoints of instrument l whose target is before `now`: the book has not
  // changed since, so its state now is its state then.
  void resolve(std::uint16_t l, std::uint64_t now) {
    auto& queues = pending_[l];
    for (std::size_t h = 0; h < kHorizons; ++h) {
      auto& q = queues[h];
      while (!q.empty() && q.front().target < now) {
        set_mid(q.front().slot, h, mid2(l));
        q.pop_front();
      }
    }
  }

  void set_mid(std::uint32_t s, std::size_t h, std::int32_t mid) {
    slots_[s].rec.mid2_after[h] = mid;
    if (mid == kNoMid) {
      ++stats_.markouts_no_mid;
    } else {
      ++stats_.markouts;
    }
    release(s);
  }

  void close(std::uint64_t now) {
    closed_ = true;
    for (const std::uint16_t l : waiting_) {
      auto& queues = pending_[l];
      for (std::size_t h = 0; h < kHorizons; ++h) {
        auto& q = queues[h];
        while (!q.empty()) {
          set_mid(q.front().slot, h, q.front().target <= now ? mid2(l) : kNoMid);
          q.pop_front();
        }
      }
    }
    waiting_.clear();
    std::fill(is_waiting_.begin(), is_waiting_.end(), false);
  }

  void release(std::uint32_t s) {
    if (--slots_[s].holds > 0) return;
    const QueueRecord& r = slots_[s].rec;
    ++stats_.records;
    ++stats_.outcomes[r.outcome];
    if (sink_) sink_(r);
    free_.push_back(s);
    --live_records_;
  }

  Replay<Book> replay_;
  std::uint64_t start_, end_;
  Sink sink_;
  std::vector<bool> chosen_ = std::vector<bool>(65'536, false);
  std::unordered_map<std::uint64_t, Meta> meta_;
  std::vector<Slot> slots_;
  std::vector<std::uint32_t> free_;
  std::vector<std::array<std::deque<Pending>, kHorizons>> pending_ =
      std::vector<std::array<std::deque<Pending>, kHorizons>>(65'536);
  std::vector<std::uint16_t> waiting_;  // instruments that have had a midpoint awaited
  std::vector<bool> is_waiting_ = std::vector<bool>(65'536, false);
  std::vector<std::pair<OrderId, Quantity>> ahead_;
  std::uint64_t live_records_ = 0;
  bool closed_ = false;
  QueueStats stats_;
};

}  // namespace alphaloop::itch
