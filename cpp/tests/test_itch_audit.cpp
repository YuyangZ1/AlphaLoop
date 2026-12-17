// Tests for the replay audit (itch_audit.hpp): where each executed order stood
// in the rebuilt book, and crossed or locked touches, by session. Typed: every
// case runs on both books.

#include <gtest/gtest.h>

#include <cstdint>

#include "alphaloop/itch.hpp"
#include "alphaloop/itch_audit.hpp"
#include "alphaloop/map_order_book.hpp"
#include "alphaloop/order_book.hpp"

namespace {

namespace itch = alphaloop::itch;
using alphaloop::MapOrderBook;
using alphaloop::OrderBook;
using itch::Session;

constexpr std::uint16_t kA = 5;
constexpr std::uint16_t kB = 6;

itch::Header hdr(char type, std::uint16_t locate, std::uint64_t ts) { return itch::Header{type, locate, 0, ts}; }
itch::AddOrder add(std::uint16_t loc, std::uint64_t ref, char side, std::uint32_t shares, itch::Price4 price,
                   std::uint64_t ts = 0) {
  return itch::AddOrder{hdr('A', loc, ts), ref, side, shares, itch::Symbol{}, price, false};
}
itch::OrderExecuted exec(std::uint16_t loc, std::uint64_t ref, std::uint32_t shares, std::uint64_t ts = 0) {
  return itch::OrderExecuted{hdr('E', loc, ts), ref, shares, 0};
}
itch::OrderExecutedWithPrice exec_at(std::uint16_t loc, std::uint64_t ref, std::uint32_t shares,
                                     std::uint64_t ts = 0) {
  return itch::OrderExecutedWithPrice{hdr('C', loc, ts), ref, shares, 0, false, 1'000'000};
}
itch::OrderDelete del(std::uint16_t loc, std::uint64_t ref, std::uint64_t ts = 0) {
  return itch::OrderDelete{hdr('D', loc, ts), ref};
}
itch::SystemEvent sys(char code, std::uint64_t ts) { return itch::SystemEvent{hdr('S', 0, ts), code}; }
itch::TradingAction action(std::uint16_t loc, char state, std::uint64_t ts) {
  return itch::TradingAction{hdr('H', loc, ts), itch::Symbol{}, state};
}

// $100.00, $100.01, ... as ITCH Price(4).
constexpr itch::Price4 cents(int c) { return static_cast<itch::Price4>(1'000'000 + 100 * c); }

template <class Book>
class ItchAudit : public ::testing::Test {
 protected:
  itch::Audit<Book> audit;
  const itch::ExecutionPlaces& e(Session s) {
    return audit.stats().executions[static_cast<std::size_t>(s)];
  }
  const itch::TouchEpisodes& touch(Session s) { return audit.stats().touch[static_cast<std::size_t>(s)]; }
};

using Books = ::testing::Types<MapOrderBook, OrderBook>;
TYPED_TEST_SUITE(ItchAudit, Books);

TYPED_TEST(ItchAudit, ExecutionFirstAtTheBestFollowsPriceTimePriority) {
  auto& a = this->audit;
  a.on(add(kA, 1, 'B', 100, cents(0)));
  a.on(add(kA, 2, 'B', 100, cents(0)));
  a.on(add(kA, 3, 'S', 100, cents(2)));
  a.on(exec(kA, 1, 40));   // first in the queue at the best bid
  a.on(exec(kA, 1, 60));   // still first, then gone
  a.on(exec(kA, 2, 100));  // now first
  a.on(exec(kA, 3, 10));   // first at the best ask
  const auto& p = this->e(Session::Pre);
  EXPECT_EQ(p.first_at_best, 4u);
  EXPECT_EQ(p.behind_at_best, 0u);
  EXPECT_EQ(p.below_best, 0u);
  EXPECT_TRUE(a.stats().exceptions.empty());
  EXPECT_EQ(a.replay().stats().errors(), 0u);
}

TYPED_TEST(ItchAudit, ExecutionBehindOthersAtTheBestIsCounted) {
  auto& a = this->audit;
  for (std::uint64_t ref = 1; ref <= 5; ++ref) a.on(add(kA, ref, 'S', 100, cents(1)));
  a.on(exec(kA, 2, 10));  // one order ahead
  a.on(exec(kA, 5, 10));  // four ahead
  const auto& p = this->e(Session::Pre);
  EXPECT_EQ(p.behind_at_best, 2u);
  EXPECT_EQ(p.ahead[0], 1u);  // 1 ahead
  EXPECT_EQ(p.ahead[1], 1u);  // 2-10 ahead
  ASSERT_EQ(a.stats().exceptions.size(), 2u);
  EXPECT_EQ(a.stats().exceptions[0].kind, 'E');
  EXPECT_EQ(a.stats().exceptions[1].ahead, 4u);
}

TYPED_TEST(ItchAudit, ExecutionBelowTheBestIsCountedWithItsDistance) {
  auto& a = this->audit;
  a.on(add(kA, 1, 'B', 100, cents(10)));
  a.on(add(kA, 2, 'B', 100, cents(9)));
  a.on(add(kA, 3, 'B', 100, cents(-40)));
  a.on(exec(kA, 2, 10));  // one level below the best bid
  a.on(exec(kA, 3, 10));  // fifty levels below
  const auto& p = this->e(Session::Pre);
  EXPECT_EQ(p.below_best, 2u);
  EXPECT_EQ(p.levels_away[0], 1u);
  EXPECT_EQ(p.levels_away[2], 1u);
  EXPECT_EQ(a.stats().exceptions[1].best - a.stats().exceptions[1].price, 50);
}

TYPED_TEST(ItchAudit, ExecutionsAtAPriceAreKeptApart) {
  auto& a = this->audit;
  a.on(add(kA, 1, 'B', 100, cents(0)));
  a.on(add(kA, 2, 'B', 100, cents(0)));
  a.on(exec_at(kA, 2, 100));  // a cross may fill orders out of queue order
  const auto& c = a.stats().executions_at_price[static_cast<std::size_t>(Session::Pre)];
  EXPECT_EQ(c.behind_at_best, 1u);
  EXPECT_EQ(this->e(Session::Pre).total(), 0u);
  EXPECT_EQ(a.stats().exceptions.at(0).kind, 'C');
}

TYPED_TEST(ItchAudit, SessionsFollowSystemEventsAndTradingActions) {
  auto& a = this->audit;
  a.on(add(kA, 1, 'B', 100, cents(0)));
  a.on(add(kB, 2, 'B', 100, cents(0)));
  a.on(exec(kA, 1, 1, 10));
  a.on(sys('Q', 20));  // market hours start
  a.on(exec(kA, 1, 1, 30));
  a.on(action(kB, 'H', 35));  // B halted
  a.on(exec(kB, 2, 1, 40));
  a.on(action(kB, 'T', 45));
  a.on(exec(kB, 2, 1, 50));
  a.on(sys('M', 60));  // market hours end
  a.on(exec(kA, 1, 1, 70));
  EXPECT_EQ(this->e(Session::Pre).total(), 1u);
  EXPECT_EQ(this->e(Session::Regular).total(), 2u);
  EXPECT_EQ(this->e(Session::NotTrading).total(), 1u);
  EXPECT_EQ(this->e(Session::Post).total(), 1u);
}

TYPED_TEST(ItchAudit, CrossedAndLockedTouchesAreTimed) {
  auto& a = this->audit;
  a.on(sys('Q', 0));
  a.on(add(kA, 1, 'B', 100, cents(5), 100));
  a.on(add(kA, 2, 'S', 100, cents(5), 200));  // locked from 200
  a.on(add(kA, 3, 'B', 100, cents(6), 260));  // crossed from 260
  a.on(del(kA, 3, 300));                      // locked again from 300
  a.on(del(kA, 2, 450));                      // normal
  a.on(add(kB, 4, 'S', 100, cents(1), 500));
  a.on(add(kB, 5, 'B', 100, cents(2), 520));  // crossed, still open at the end
  a.on(sys('E', 600));
  a.finish();
  const auto& t = this->touch(Session::Regular);
  EXPECT_EQ(t.locked, 2u);
  EXPECT_EQ(t.crossed, 2u);
  EXPECT_EQ(t.locked_ns, (260u - 200u) + (450u - 300u));
  EXPECT_EQ(t.crossed_ns, (300u - 260u) + (600u - 520u));
  EXPECT_EQ(this->touch(Session::Pre).locked + this->touch(Session::Pre).crossed, 0u);
}

TYPED_TEST(ItchAudit, OrdersPassedOverAreFollowedToTheirNextEvent) {
  auto& a = this->audit;
  itch::AddOrder f = add(kA, 1, 'S', 100, cents(1));
  f.attributed = true;  // an F message, with an MPID
  a.on(f);
  a.on(add(kA, 2, 'S', 100, cents(1)));
  a.on(add(kA, 3, 'S', 100, cents(1)));
  a.on(add(kB, 9, 'B', 100, cents(0)));
  a.on(add(kB, 10, 'B', 100, cents(0)));
  a.on(exec(kA, 2, 100, 1'000));  // passes over order 1
  a.on(exec(kA, 3, 100, 1'000));  // passes over order 1 again: counted once
  a.on(del(kA, 1, 1'000));        // then deleted, in the same nanosecond
  a.on(exec(kB, 10, 100, 5'000));  // passes over order 9
  a.on(exec(kB, 9, 100, 2'000'000));  // which trades 1.995 ms later
  const auto& sk = a.stats().skipped;
  EXPECT_EQ(sk.orders, 2u);
  EXPECT_EQ(sk.attributed, 1u);
  EXPECT_EQ(sk.deleted, 1u);
  EXPECT_EQ(sk.executed, 1u);
  EXPECT_EQ(sk.delay[0], 1u);  // same nanosecond
  EXPECT_EQ(sk.delay[2], 1u);  // under a second
}

TYPED_TEST(ItchAudit, PassedOverTimingIsExactAndAttributionSurvivesReplace) {
  auto& a = this->audit;
  itch::AddOrder f = add(kA, 1, 'S', 100, cents(1));
  f.attributed = true;
  a.on(f);
  a.on(itch::OrderReplace{hdr('U', kA, 0), 1, 7, 100, cents(1)});  // still attributed, as 7
  a.on(add(kA, 2, 'S', 100, cents(1)));
  a.on(exec(kA, 2, 100, 1'000));  // passes over order 7
  a.on(exec(kA, 7, 100, 1'500));  // 500 ns later: not the same nanosecond
  const auto& sk = a.stats().skipped;
  EXPECT_EQ(sk.orders, 1u);
  EXPECT_EQ(sk.attributed, 1u);
  EXPECT_EQ(sk.delay[0], 0u);
  EXPECT_EQ(sk.delay[1], 1u);  // under a millisecond
}

TYPED_TEST(ItchAudit, KeepsOnlyTheFirstExceptions) {
  itch::Audit<TypeParam> a([] { return std::make_unique<TypeParam>(); }, 3);
  for (std::uint64_t ref = 1; ref <= 10; ++ref) a.on(add(kA, ref, 'S', 100, cents(1)));
  for (std::uint64_t ref = 10; ref >= 2; --ref) a.on(exec(kA, ref, 100));
  EXPECT_EQ(a.stats().executions[0].behind_at_best, 9u);
  EXPECT_EQ(a.stats().exceptions.size(), 3u);
}

}  // namespace
