// Tests for the queue-position study (itch_queue.hpp): the execution count of
// pass 1 and the order records of pass 2. Messages are given as decoded
// structs. Typed: every QueueStudy case runs on both books.

#include <gtest/gtest.h>

#include <cstddef>
#include <cstdint>
#include <memory>
#include <vector>

#include "alphaloop/itch.hpp"
#include "alphaloop/itch_queue.hpp"
#include "alphaloop/map_order_book.hpp"
#include "alphaloop/order_book.hpp"

namespace {

namespace itch = alphaloop::itch;
using alphaloop::MapOrderBook;
using alphaloop::OrderBook;
using itch::QueueRecord;

constexpr std::uint16_t kAapl = 13;
constexpr std::uint16_t kMsft = 77;

constexpr std::uint64_t at(int h, int m, double s = 0) {
  return (static_cast<std::uint64_t>(h) * 3600 + static_cast<std::uint64_t>(m) * 60) * itch::kSecondNs +
         static_cast<std::uint64_t>(s * 1e9);
}
constexpr std::uint64_t kOpen = at(9, 30);
constexpr std::uint64_t kStart = at(10, 0);
constexpr std::uint64_t kEnd = at(15, 30);
constexpr std::uint64_t kClose = at(16, 0);

itch::Header hdr(char type, std::uint16_t locate, std::uint64_t ts) { return itch::Header{type, locate, 0, ts}; }
constexpr itch::Price4 usd(double dollars) { return static_cast<itch::Price4>(dollars * 10'000 + 0.5); }
std::int32_t level(double dollars) { return static_cast<std::int32_t>(itch::level_index(usd(dollars))); }

itch::AddOrder add(std::uint16_t l, std::uint64_t ts, std::uint64_t ref, char side, std::uint32_t shares,
                   double price, bool attributed = false) {
  return itch::AddOrder{hdr(attributed ? 'F' : 'A', l, ts), ref, side, shares, itch::Symbol{}, usd(price),
                        attributed};
}
itch::OrderExecuted exec(std::uint16_t l, std::uint64_t ts, std::uint64_t ref, std::uint32_t shares) {
  return itch::OrderExecuted{hdr('E', l, ts), ref, shares, 0};
}
itch::OrderExecutedWithPrice exec_at(std::uint16_t l, std::uint64_t ts, std::uint64_t ref, std::uint32_t shares,
                                     double price) {
  return itch::OrderExecutedWithPrice{hdr('C', l, ts), ref, shares, 0, true, usd(price)};
}
itch::OrderCancel cancel(std::uint16_t l, std::uint64_t ts, std::uint64_t ref, std::uint32_t shares) {
  return itch::OrderCancel{hdr('X', l, ts), ref, shares};
}
itch::OrderDelete del(std::uint16_t l, std::uint64_t ts, std::uint64_t ref) {
  return itch::OrderDelete{hdr('D', l, ts), ref};
}
itch::OrderReplace replace(std::uint16_t l, std::uint64_t ts, std::uint64_t old_ref, std::uint64_t new_ref,
                           std::uint32_t shares, double price) {
  return itch::OrderReplace{hdr('U', l, ts), old_ref, new_ref, shares, usd(price)};
}
itch::SystemEvent event(std::uint64_t ts, char code) { return itch::SystemEvent{hdr('S', 0, ts), code}; }

// ---- The record layout --------------------------------------------------------------

// Python reads the records with a fixed numpy dtype (queue_study/records.py);
// its test checks the same offsets.
TEST(QueueRecordLayout, OffsetsAreFixed) {
  EXPECT_EQ(sizeof(QueueRecord), 104u);
  EXPECT_EQ(offsetof(QueueRecord, ref), 0u);
  EXPECT_EQ(offsetof(QueueRecord, add_time), 8u);
  EXPECT_EQ(offsetof(QueueRecord, end_time), 16u);
  EXPECT_EQ(offsetof(QueueRecord, first_fill_time), 24u);
  EXPECT_EQ(offsetof(QueueRecord, price), 32u);
  EXPECT_EQ(offsetof(QueueRecord, own_best_before), 36u);
  EXPECT_EQ(offsetof(QueueRecord, other_best), 40u);
  EXPECT_EQ(offsetof(QueueRecord, mid2_at_fill), 44u);
  EXPECT_EQ(offsetof(QueueRecord, mid2_after), 48u);
  EXPECT_EQ(offsetof(QueueRecord, shares), 60u);
  EXPECT_EQ(offsetof(QueueRecord, ahead_orders), 64u);
  EXPECT_EQ(offsetof(QueueRecord, ahead_shares), 68u);
  EXPECT_EQ(offsetof(QueueRecord, ahead_attributed_shares), 72u);
  EXPECT_EQ(offsetof(QueueRecord, filled_shares), 76u);
  EXPECT_EQ(offsetof(QueueRecord, filled_at_price), 80u);
  EXPECT_EQ(offsetof(QueueRecord, ahead_mean_age_ms), 84u);
  EXPECT_EQ(offsetof(QueueRecord, ahead_weighted_age_ms), 88u);
  EXPECT_EQ(offsetof(QueueRecord, locate), 92u);
  EXPECT_EQ(offsetof(QueueRecord, side), 94u);
  EXPECT_EQ(offsetof(QueueRecord, outcome), 95u);
  EXPECT_EQ(offsetof(QueueRecord, flags), 96u);
}

// ---- Pass 1 ------------------------------------------------------------------------

TEST(ExecutionCount, CountsMarketHoursExecutionsAndRanksInstruments) {
  itch::ExecutionCount c;
  c.on(itch::StockDirectory{hdr('R', kAapl, 1), itch::Symbol{}, 'C', 'N'});
  c.on(itch::StockDirectory{hdr('R', kMsft, 1), itch::Symbol{}, 'Q', 'Y'});
  c.on(add(kAapl, at(9, 0), 1, 'B', 100, 10.00));
  c.on(exec(kAapl, at(9, 1), 1, 10));  // before the open: not counted
  c.on(event(kOpen, 'Q'));
  c.on(exec(kAapl, at(9, 31), 1, 10));
  c.on(exec_at(kAapl, at(9, 32), 1, 10, 10.01));
  c.on(exec(kMsft, at(9, 33), 2, 10));
  c.on(exec(kMsft, at(9, 34), 2, 10));
  c.on(exec(5, at(9, 35), 3, 10));
  c.on(event(kClose, 'M'));
  c.on(exec(5, at(16, 1), 3, 10));  // after the close: not counted
  EXPECT_EQ(c.open(), kOpen);
  EXPECT_EQ(c.close(), kClose);
  EXPECT_EQ(c.count(kAapl), 2u);
  EXPECT_EQ(c.count(kMsft), 2u);
  EXPECT_EQ(c.count(5), 1u);
  // Ties go to the lower locate code.
  EXPECT_EQ(c.top(2), (std::vector<std::uint16_t>{kAapl, kMsft}));
  EXPECT_EQ(c.top(10), (std::vector<std::uint16_t>{kAapl, kMsft, 5}));
  EXPECT_TRUE(c.top(0).empty());
  EXPECT_EQ(c.issue_classification(kAapl), 'C');
  EXPECT_EQ(c.etp(kMsft), 'Y');
  EXPECT_EQ(c.etp(5), '?');  // no directory entry
}

TEST(ExecutionCount, NoMarketHoursWithoutSystemEvents) {
  itch::ExecutionCount c;
  c.on(exec(kAapl, at(10, 0), 1, 10));
  EXPECT_FALSE(c.open().has_value());
  EXPECT_EQ(c.count(kAapl), 0u);
  EXPECT_TRUE(c.top(5).empty());
}

// ---- Pass 2 ------------------------------------------------------------------------

template <class Book>
class QueueStudy : public ::testing::Test {
 protected:
  std::vector<QueueRecord> out;
  std::unique_ptr<itch::QueueStudy<Book>> study = make({kAapl});

  std::unique_ptr<itch::QueueStudy<Book>> make(const std::vector<std::uint16_t>& chosen) {
    return std::make_unique<itch::QueueStudy<Book>>(chosen, kStart, kEnd,
                                                     [this](const QueueRecord& r) { out.push_back(r); });
  }
  const QueueRecord* record(std::uint64_t ref) const {
    for (const auto& r : out) {
      if (r.ref == ref) return &r;
    }
    return nullptr;
  }
};

using Books = ::testing::Types<MapOrderBook, OrderBook>;
TYPED_TEST_SUITE(QueueStudy, Books);

TYPED_TEST(QueueStudy, RecordsChosenInstrumentsInsideTheWindowAtTheBest) {
  auto& s = *this->study;
  s.on(add(kAapl, at(9, 59), 1, 'B', 100, 10.00));  // before the window
  s.on(add(kAapl, at(10, 0), 2, 'B', 100, 10.00));  // joins the best
  s.on(add(kAapl, at(10, 1), 3, 'B', 100, 9.99));   // behind the best
  s.on(add(kAapl, at(10, 2), 4, 'S', 100, 10.05));  // the ask side, empty: sets the best
  s.on(add(kMsft, at(10, 3), 5, 'B', 100, 50.00));  // not chosen
  s.on(add(kAapl, at(15, 30), 6, 'B', 100, 10.00));  // the window's end is excluded
  EXPECT_TRUE(this->out.empty());                    // nothing has ended
  s.finish();
  ASSERT_EQ(this->out.size(), 2u);
  EXPECT_NE(this->record(2), nullptr);
  EXPECT_NE(this->record(4), nullptr);
  const auto& st = s.stats();
  EXPECT_EQ(st.adds_followed, 5u);  // every add on AAPL, all day
  EXPECT_EQ(st.adds_in_window, 3u);
  EXPECT_EQ(st.records, 2u);
  EXPECT_EQ(st.outcomes[0], 2u);  // both still open
}

TYPED_TEST(QueueStudy, AJoiningOrderSeesTheSharesOrdersAgeAndAttributionAhead) {
  auto& s = *this->study;
  s.on(add(kAapl, at(10, 0, 0), 9, 'S', 500, 10.02));
  s.on(add(kAapl, at(10, 0, 0), 1, 'B', 100, 10.00));
  s.on(add(kAapl, at(10, 0, 1), 2, 'B', 200, 10.00, true));
  s.on(add(kAapl, at(10, 0, 2), 7, 'B', 999, 9.99));  // another level: not ahead
  s.on(add(kAapl, at(10, 0, 3), 3, 'B', 300, 10.00));
  s.finish();
  const QueueRecord* first = this->record(1);
  ASSERT_NE(first, nullptr);
  EXPECT_EQ(first->flags & itch::kImproves, itch::kImproves);  // the bid side was empty
  EXPECT_EQ(first->own_best_before, itch::kNoPrice);
  EXPECT_EQ(first->other_best, level(10.02));
  EXPECT_EQ(first->ahead_orders, 0u);
  EXPECT_EQ(first->ahead_shares, 0u);

  const QueueRecord* second = this->record(2);
  ASSERT_NE(second, nullptr);
  EXPECT_EQ(second->flags, itch::kAttributed);

  const QueueRecord* r = this->record(3);
  ASSERT_NE(r, nullptr);
  EXPECT_EQ(r->flags, 0);
  EXPECT_EQ(r->side, 0);
  EXPECT_EQ(r->price, level(10.00));
  EXPECT_EQ(r->own_best_before, level(10.00));
  EXPECT_EQ(r->shares, 300u);
  EXPECT_EQ(r->ahead_orders, 2u);
  EXPECT_EQ(r->ahead_shares, 300u);
  EXPECT_EQ(r->ahead_attributed_shares, 200u);
  EXPECT_FLOAT_EQ(r->ahead_mean_age_ms, 2500.0f);                          // 3 s and 2 s
  EXPECT_FLOAT_EQ(r->ahead_weighted_age_ms, (3000.0f * 100 + 2000.0f * 200) / 300);
  EXPECT_EQ(this->record(7), nullptr);
  EXPECT_EQ(s.stats().age_missing, 0u);
}

TYPED_TEST(QueueStudy, AFillWaitsForItsMidpointsBeforeTheRecordIsWritten) {
  auto& s = *this->study;
  s.on(event(kOpen, 'Q'));
  s.on(add(kAapl, at(10, 0, 0), 2, 'B', 100, 9.99));
  s.on(add(kAapl, at(10, 0, 0), 9, 'S', 100, 10.02));
  s.on(add(kAapl, at(10, 0, 1), 1, 'B', 100, 10.00));
  s.on(exec(kAapl, at(10, 0, 5), 1, 100));  // filled, at 10:00:05
  EXPECT_EQ(this->record(1), nullptr);      // three midpoints awaited
  s.on(add(kAapl, at(10, 0, 5.5), 10, 'S', 100, 10.01));
  s.on(add(kAapl, at(10, 0, 7), 11, 'B', 100, 9.98));  // resolves +1 s (10:00:06)
  s.on(cancel(kAapl, at(10, 0, 20), 10, 100));          // resolves +10 s (10:00:15), before it applies
  EXPECT_EQ(this->record(1), nullptr);                  // +60 s still awaited
  s.on(add(kAapl, at(10, 1, 6), 12, 'B', 100, 9.97));   // resolves +60 s (10:01:05)
  const QueueRecord* r = this->record(1);
  ASSERT_NE(r, nullptr);
  EXPECT_EQ(r->outcome, static_cast<std::uint8_t>(itch::Outcome::Filled));
  EXPECT_EQ(r->filled_shares, 100u);
  EXPECT_EQ(r->filled_at_price, 0u);
  EXPECT_EQ(r->first_fill_time, at(10, 0, 5));
  EXPECT_EQ(r->end_time, at(10, 0, 5));
  EXPECT_EQ(r->mid2_at_fill, level(10.00) + level(10.02));
  EXPECT_EQ(r->mid2_after[0], level(9.99) + level(10.01));
  EXPECT_EQ(r->mid2_after[1], level(9.99) + level(10.01));
  EXPECT_EQ(r->mid2_after[2], level(9.99) + level(10.02));
  EXPECT_EQ(s.stats().markouts, 3u);
}

TYPED_TEST(QueueStudy, TheCloseResolvesQuietBooksAndDropsLaterTargets) {
  auto& s = *this->study;
  s.on(add(kAapl, at(15, 29, 0), 2, 'B', 100, 9.99));
  s.on(add(kAapl, at(15, 29, 0), 9, 'S', 100, 10.02));
  s.on(add(kAapl, at(15, 29, 1), 1, 'B', 100, 10.00));
  s.on(add(kAapl, at(15, 29, 2), 3, 'B', 100, 10.00));
  s.on(exec(kAapl, at(15, 59, 30), 1, 100));  // +1 s and +10 s before 16:00, +60 s after
  s.on(event(kClose, 'M'));
  const QueueRecord* r = this->record(1);
  ASSERT_NE(r, nullptr);
  EXPECT_EQ(r->mid2_after[0], level(10.00) + level(10.02));
  EXPECT_EQ(r->mid2_after[1], level(10.00) + level(10.02));
  EXPECT_EQ(r->mid2_after[2], itch::kNoMid);
  EXPECT_EQ(s.stats().markouts, 2u);
  EXPECT_EQ(s.stats().markouts_no_mid, 1u);
  // A fill after the close has no midpoints to wait for.
  s.on(exec(kAapl, at(16, 5), 3, 100));
  r = this->record(3);
  ASSERT_NE(r, nullptr);
  EXPECT_EQ(r->first_fill_time, at(16, 5));
  EXPECT_EQ(r->mid2_at_fill, level(10.00) + level(10.02));  // itself still the best bid
  EXPECT_EQ(r->mid2_after[0], itch::kNoMid);
  EXPECT_EQ(s.stats().markouts_no_mid, 4u);
}

TYPED_TEST(QueueStudy, AOneSidedBookHasNoMidpoint) {
  auto& s = *this->study;
  s.on(add(kAapl, at(10, 0, 0), 1, 'B', 100, 10.00));
  s.on(exec(kAapl, at(10, 0, 1), 1, 100));  // no ask: no midpoint at the fill
  s.on(add(kAapl, at(10, 0, 3), 2, 'B', 100, 9.99));  // resolves +1 s: still no ask
  s.finish();
  const QueueRecord* r = this->record(1);
  ASSERT_NE(r, nullptr);
  EXPECT_EQ(r->mid2_at_fill, itch::kNoMid);
  EXPECT_EQ(r->mid2_after[0], itch::kNoMid);
  EXPECT_EQ(r->mid2_after[1], itch::kNoMid);  // the feed ended first
  EXPECT_EQ(s.stats().markouts, 0u);
  EXPECT_EQ(s.stats().markouts_no_mid, 3u);
}

TYPED_TEST(QueueStudy, PartFillsThenACancelIsCancelledWithTheSharesFilled) {
  auto& s = *this->study;
  s.on(add(kAapl, at(10, 0, 0), 9, 'S', 100, 10.02));
  s.on(add(kAapl, at(10, 0, 0), 1, 'B', 300, 10.00));
  s.on(add(kAapl, at(10, 0, 0), 2, 'B', 300, 10.00));
  s.on(exec(kAapl, at(10, 0, 1), 1, 100));
  s.on(exec_at(kAapl, at(10, 0, 2), 1, 50, 10.01));
  s.on(del(kAapl, at(10, 0, 3), 1));
  s.on(cancel(kAapl, at(10, 0, 4), 2, 100));  // part: still resting
  s.on(cancel(kAapl, at(10, 0, 5), 2, 200));  // the rest: gone
  s.finish();
  const QueueRecord* r = this->record(1);
  ASSERT_NE(r, nullptr);
  EXPECT_EQ(r->outcome, static_cast<std::uint8_t>(itch::Outcome::Cancelled));
  EXPECT_EQ(r->filled_shares, 150u);
  EXPECT_EQ(r->filled_at_price, 50u);
  EXPECT_EQ(r->first_fill_time, at(10, 0, 1));
  EXPECT_EQ(r->end_time, at(10, 0, 3));
  r = this->record(2);
  ASSERT_NE(r, nullptr);
  EXPECT_EQ(r->outcome, static_cast<std::uint8_t>(itch::Outcome::Cancelled));
  EXPECT_EQ(r->filled_shares, 0u);
  EXPECT_EQ(r->end_time, at(10, 0, 5));
  EXPECT_EQ(r->first_fill_time, 0u);
}

TYPED_TEST(QueueStudy, AReplaceEndsTheRecordAndTheNewReferenceAgesFromTheReplace) {
  auto& s = *this->study;
  s.on(add(kAapl, at(10, 0, 0), 1, 'B', 100, 10.00, true));
  s.on(replace(kAapl, at(10, 0, 2), 1, 5, 100, 10.00));  // same price, to the back
  s.on(add(kAapl, at(10, 0, 3), 6, 'B', 100, 10.00));
  s.finish();
  const QueueRecord* r = this->record(1);
  ASSERT_NE(r, nullptr);
  EXPECT_EQ(r->outcome, static_cast<std::uint8_t>(itch::Outcome::Replaced));
  EXPECT_EQ(r->end_time, at(10, 0, 2));
  EXPECT_EQ(this->record(5), nullptr);  // a replace is not an add
  r = this->record(6);
  ASSERT_NE(r, nullptr);
  EXPECT_EQ(r->ahead_orders, 1u);
  EXPECT_EQ(r->ahead_attributed_shares, 100u);  // the attribution goes with the order
  EXPECT_FLOAT_EQ(r->ahead_mean_age_ms, 1000.0f);
}

TYPED_TEST(QueueStudy, LeavesTheReplayAsItIs) {
  itch::QueueStudy<TypeParam> s({kAapl}, kStart, kEnd, nullptr);
  itch::Replay<TypeParam> plain;
  const auto both = [&](const auto& m) {
    s.on(m);
    plain.on(m);
  };
  both(add(kAapl, at(10, 0), 1, 'B', 100, 10.00));
  both(add(kMsft, at(10, 0), 2, 'S', 100, 50.00));
  both(exec(kAapl, at(10, 1), 1, 40));
  both(replace(kMsft, at(10, 2), 2, 3, 80, 50.01));
  both(cancel(kAapl, at(10, 3), 1, 10));
  both(del(kAapl, at(10, 4), 99));  // unknown: counted the same way
  both(add(kAapl, at(10, 5), 4, 'X', 100, 10.00));  // bad side
  s.finish();
  const auto& a = s.replay_stats();
  const auto& b = plain.stats();
  EXPECT_EQ(a.adds, b.adds);
  EXPECT_EQ(a.executions, b.executions);
  EXPECT_EQ(a.replaces, b.replaces);
  EXPECT_EQ(a.cancels, b.cancels);
  EXPECT_EQ(a.unknown_order, 1u);
  EXPECT_EQ(a.bad_side, 1u);
  EXPECT_EQ(a.errors(), b.errors());
  EXPECT_EQ(a.live_orders, b.live_orders);
  EXPECT_EQ(s.stats().records, 1u);  // order 1, still open
}

}  // namespace
