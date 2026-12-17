#pragma once

// Auditing a replayed ITCH day against the exchange's own record.
//
// The feed says which resting order each execution hit. Under price-time
// priority that order must be at its side's best price and first in that
// level's queue. Audit<Book> replays the day (itch_replay.hpp) and, before
// each execution is applied, asks the rebuilt book where the executed order
// stands: first in the queue at the best price, behind other orders at the
// best price, or behind the best price. A rebuilt book that agrees with
// NASDAQ's matching puts every plain execution (E) first at the best.
//
// It also watches the touch of every book after each message: a book whose
// best bid is above its best ask is crossed, one where they are equal is
// locked. Episodes are counted, with their length, by session (before,
// during and after market hours, from the system events) and separately when
// the instrument is not trading (halted or paused, from trading actions).
//
// Aggregates only, plus the first few exceptions of each kind for local
// inspection.

#include <array>
#include <cstddef>
#include <cstdint>
#include <cstdlib>
#include <optional>
#include <string>
#include <unordered_map>
#include <unordered_set>
#include <utility>
#include <vector>

#include "alphaloop/itch.hpp"
#include "alphaloop/itch_replay.hpp"
#include "alphaloop/types.hpp"

namespace alphaloop::itch {

enum class Session : std::uint8_t { Pre, Regular, Post, NotTrading };
inline constexpr std::size_t kSessions = 4;
inline const char* session_name(std::size_t s) {
  static const char* names[kSessions] = {"pre-market", "market hours", "after hours", "not trading"};
  return names[s];
}

// Where the executed order stood, for one kind of execution in one session.
struct ExecutionPlaces {
  std::uint64_t first_at_best = 0;   // price-time priority holds
  std::uint64_t behind_at_best = 0;  // at the best price, other orders ahead
  std::uint64_t below_best = 0;      // a better price was resting on its side
  // Orders ahead, for behind_at_best: 1, 2-10, 11-100, more.
  std::array<std::uint64_t, 4> ahead{};
  // Levels from the best, for below_best: 1, 2-10, 11-100, more.
  std::array<std::uint64_t, 4> levels_away{};

  std::uint64_t total() const { return first_at_best + behind_at_best + below_best; }
};

struct TouchEpisodes {
  std::uint64_t crossed = 0;  // best bid above best ask
  std::uint64_t locked = 0;   // best bid equal to best ask
  std::uint64_t crossed_ns = 0;
  std::uint64_t locked_ns = 0;
};

// The orders a plain execution passed over: first at the best price when an
// order behind them was executed. What happened to each next, and how soon.
struct SkippedFronts {
  std::uint64_t orders = 0;      // distinct orders passed over
  std::uint64_t attributed = 0;  // of them, added with a market participant id (F)
  // Next event on the order: executed (E or C), part cancelled (X), deleted
  // (D), replaced (U).
  std::uint64_t executed = 0, part_cancelled = 0, deleted = 0, replaced = 0;
  // Time to that event: same nanosecond, under 1 ms, under 1 s, later.
  std::array<std::uint64_t, 4> delay{};
};

struct AuditException {
  char kind;  // 'E' or 'C'
  std::uint16_t locate;
  std::uint64_t timestamp;
  Price price;
  Price best;
  std::size_t ahead;
};

struct AuditStats {
  std::array<ExecutionPlaces, kSessions> executions{};           // E
  std::array<ExecutionPlaces, kSessions> executions_at_price{};  // C
  std::array<TouchEpisodes, kSessions> touch{};
  SkippedFronts skipped;
  std::vector<AuditException> exceptions;  // the first few
};

inline std::size_t bucket(std::uint64_t n) {
  if (n <= 1) return 0;
  if (n <= 10) return 1;
  if (n <= 100) return 2;
  return 3;
}

template <class Book>
class Audit {
 public:
  using MakeBook = typename Replay<Book>::MakeBook;

  explicit Audit(MakeBook make = [] { return std::make_unique<Book>(); }, std::size_t keep_exceptions = 20,
                 ReplacePriority replace_priority = ReplacePriority::ToBack)
      : replay_(std::move(make), replace_priority), keep_exceptions_(keep_exceptions) {}

  // ---- Handler interface -------------------------------------------------------

  void on(const SystemEvent& m) {
    now_ = m.h.timestamp;
    if (m.code == 'Q') market_ = Session::Regular;
    if (m.code == 'M') market_ = Session::Post;
    replay_.on(m);
  }
  void on(const TradingAction& m) {
    now_ = m.h.timestamp;
    trading_[m.h.locate] = m.state == 'T' ? 1 : 0;
    replay_.on(m);
  }
  void on(const OrderExecuted& m) {
    next_event(m.ref, m.h.timestamp, Fate::Executed);
    place(stats_.executions, 'E', m.h, m.ref);
    apply(m);
  }
  void on(const OrderExecutedWithPrice& m) {
    next_event(m.ref, m.h.timestamp, Fate::Executed);
    place(stats_.executions_at_price, 'C', m.h, m.ref);
    apply(m);
  }
  void on(const AddOrder& m) {
    if (m.attributed) attributed_.insert(m.ref);
    apply(m);
  }
  void on(const OrderCancel& m) {
    next_event(m.ref, m.h.timestamp, Fate::PartCancelled);
    apply(m);
  }
  void on(const OrderDelete& m) {
    next_event(m.ref, m.h.timestamp, Fate::Deleted);
    attributed_.erase(m.ref);
    apply(m);
  }
  void on(const OrderReplace& m) {
    next_event(m.old_ref, m.h.timestamp, Fate::Replaced);
    if (attributed_.erase(m.old_ref) != 0) attributed_.insert(m.new_ref);
    apply(m);
  }
  template <class T>
  void on(const T& m) {
    now_ = m.h.timestamp;
    replay_.on(m);
  }
  void on_other(const Header& h) {
    now_ = h.timestamp;
    replay_.on_other(h);
  }

  // Close the episodes still open at the end of the stream.
  void finish() {
    for (std::size_t i = 0; i < open_.size(); ++i) {
      if (open_[i].state != 0) end_episode(static_cast<std::uint16_t>(i), now_);
    }
  }

  // ---- Results -----------------------------------------------------------------

  const AuditStats& stats() const { return stats_; }
  const Replay<Book>& replay() const { return replay_; }

 private:
  struct Open {
    std::uint8_t state = 0;  // 0 normal, 1 locked, 2 crossed
    std::uint8_t session = 0;
    std::uint64_t since = 0;
  };

  Session session(std::uint16_t locate) const {
    return trading_[locate] ? market_ : Session::NotTrading;
  }

  // Where the order an execution names stands, before the execution.
  void place(std::array<ExecutionPlaces, kSessions>& by_session, char kind, const Header& h, std::uint64_t ref) {
    now_ = h.timestamp;
    const Book* b = replay_.book(h.locate);
    if (b == nullptr) return;
    const std::optional<OrderInfo> info = b->order_info(ref);
    if (!info) return;  // counted by the replay as an unknown order
    const std::optional<Price> best = info->side == Side::Buy ? b->best_bid() : b->best_ask();
    ExecutionPlaces& p = by_session[static_cast<std::size_t>(session(h.locate))];
    if (info->price == *best) {
      if (info->ahead == 0) {
        ++p.first_at_best;
        return;
      }
      ++p.behind_at_best;
      ++p.ahead[bucket(info->ahead)];
      if (kind == 'E') {
        const std::optional<OrderId> first = b->front(info->side);
        if (first && watched_.emplace(*first, h.timestamp).second) {
          ++stats_.skipped.orders;
          if (attributed_.count(*first) != 0) ++stats_.skipped.attributed;
        }
      }
    } else {
      ++p.below_best;
      ++p.levels_away[bucket(static_cast<std::uint64_t>(std::llabs(*best - info->price)))];
    }
    if (stats_.exceptions.size() < keep_exceptions_) {
      stats_.exceptions.push_back({kind, h.locate, h.timestamp, info->price, *best, info->ahead});
    }
  }

  template <class M>
  void apply(const M& m) {
    now_ = m.h.timestamp;
    replay_.on(m);
    const Book* b = replay_.book(m.h.locate);
    if (b == nullptr) return;
    const auto bid = b->best_bid();
    const auto ask = b->best_ask();
    std::uint8_t state = 0;
    if (bid && ask) state = *bid > *ask ? 2 : (*bid == *ask ? 1 : 0);
    Open& o = open_[m.h.locate];
    if (state == o.state) return;
    if (o.state != 0) end_episode(m.h.locate, m.h.timestamp);
    if (state != 0) {
      o.state = state;
      o.session = static_cast<std::uint8_t>(session(m.h.locate));
      o.since = m.h.timestamp;
      TouchEpisodes& t = stats_.touch[o.session];
      ++(state == 2 ? t.crossed : t.locked);
    }
  }

  enum class Fate { Executed, PartCancelled, Deleted, Replaced };

  // The first event on an order that was passed over.
  void next_event(std::uint64_t ref, std::uint64_t at, Fate fate) {
    if (watched_.empty()) return;
    const auto it = watched_.find(ref);
    if (it == watched_.end()) return;
    SkippedFronts& s = stats_.skipped;
    switch (fate) {
      case Fate::Executed: ++s.executed; break;
      case Fate::PartCancelled: ++s.part_cancelled; break;
      case Fate::Deleted: ++s.deleted; break;
      case Fate::Replaced: ++s.replaced; break;
    }
    const std::uint64_t d = at - it->second;
    ++s.delay[d == 0 ? 0 : d < 1'000'000 ? 1 : d < 1'000'000'000 ? 2 : 3];
    watched_.erase(it);
  }

  void end_episode(std::uint16_t locate, std::uint64_t at) {
    Open& o = open_[locate];
    TouchEpisodes& t = stats_.touch[o.session];
    (o.state == 2 ? t.crossed_ns : t.locked_ns) += at - o.since;
    o.state = 0;
  }

  Replay<Book> replay_;
  std::size_t keep_exceptions_;
  AuditStats stats_;
  Session market_ = Session::Pre;
  std::uint64_t now_ = 0;
  std::vector<std::uint8_t> trading_ = std::vector<std::uint8_t>(65'536, 1);
  std::vector<Open> open_ = std::vector<Open>(65'536);
  std::unordered_set<std::uint64_t> attributed_;              // live orders added with an MPID
  std::unordered_map<std::uint64_t, std::uint64_t> watched_;  // passed-over order -> when
};

}  // namespace alphaloop::itch
