// Tests for the ITCH replay (itch_replay.hpp): feed messages applied to one
// book per instrument. Messages are given as decoded structs; the decoding
// itself is tested in test_itch.cpp. Typed: every case runs on both books.

#include <gtest/gtest.h>

#include <cstdint>
#include <memory>
#include <utility>
#include <vector>

#include "alphaloop/itch.hpp"
#include "alphaloop/itch_replay.hpp"
#include "alphaloop/map_order_book.hpp"
#include "alphaloop/order_book.hpp"

namespace {

namespace itch = alphaloop::itch;
using alphaloop::MapOrderBook;
using alphaloop::OrderBook;
using alphaloop::Price;
using alphaloop::Quantity;
using alphaloop::Side;

constexpr std::uint16_t kAapl = 13;
constexpr std::uint16_t kMsft = 77;

itch::Header hdr(char type, std::uint16_t locate, std::uint64_t ts = 0) {
  return itch::Header{type, locate, 0, ts};
}
itch::AddOrder add(std::uint16_t locate, std::uint64_t ref, char side, std::uint32_t shares,
                   itch::Price4 price, std::uint64_t ts = 0) {
  return itch::AddOrder{hdr('A', locate, ts), ref, side, shares, itch::Symbol{}, price, false};
}
itch::OrderExecuted exec(std::uint16_t locate, std::uint64_t ref, std::uint32_t shares) {
  return itch::OrderExecuted{hdr('E', locate), ref, shares, 0};
}
itch::OrderExecutedWithPrice exec_at(std::uint16_t locate, std::uint64_t ref,
                                     std::uint32_t shares, itch::Price4 price) {
  return itch::OrderExecutedWithPrice{hdr('C', locate), ref, shares, 0, true, price};
}
itch::OrderCancel cancel(std::uint16_t locate, std::uint64_t ref, std::uint32_t shares) {
  return itch::OrderCancel{hdr('X', locate), ref, shares};
}
itch::OrderDelete del(std::uint16_t locate, std::uint64_t ref) {
  return itch::OrderDelete{hdr('D', locate), ref};
}
itch::OrderReplace replace(std::uint16_t locate, std::uint64_t old_ref, std::uint64_t new_ref,
                           std::uint32_t shares, itch::Price4 price) {
  return itch::OrderReplace{hdr('U', locate), old_ref, new_ref, shares, price};
}

// $150.25 and so on, as ITCH Price(4).
constexpr itch::Price4 usd(double dollars) { return static_cast<itch::Price4>(dollars * 10'000 + 0.5); }
Price level(double dollars) { return itch::level_index(usd(dollars)); }

template <class Book>
class ItchReplay : public ::testing::Test {
 protected:
  itch::Replay<Book> replay;
  const Book& book(std::uint16_t locate) {
    const Book* b = replay.book(locate);
    EXPECT_NE(b, nullptr);
    return *b;
  }
};

using Books = ::testing::Types<MapOrderBook, OrderBook>;
TYPED_TEST_SUITE(ItchReplay, Books);

TYPED_TEST(ItchReplay, AddsBuildOneBookPerInstrument) {
  auto& r = this->replay;
  r.on(add(kAapl, 1, 'B', 100, usd(150.25)));
  r.on(add(kAapl, 2, 'S', 200, usd(150.27)));
  r.on(add(kMsft, 3, 'B', 300, usd(105.10)));
  EXPECT_EQ(r.book_count(), 2u);
  EXPECT_EQ(this->book(kAapl).best_bid(), level(150.25));
  EXPECT_EQ(this->book(kAapl).best_ask(), level(150.27));
  EXPECT_EQ(this->book(kMsft).best_bid(), level(105.10));
  EXPECT_FALSE(this->book(kMsft).best_ask().has_value());
  EXPECT_EQ(r.stats().adds, 3u);
  EXPECT_EQ(r.stats().live_orders, 3u);
  EXPECT_EQ(r.orders_on_books(), 3u);
  EXPECT_EQ(r.book(999), nullptr);
}

TYPED_TEST(ItchReplay, CrossingAddsRestAsTheFeedSays) {
  // During a cross the book may lock or cross; the feed, not the engine,
  // decides what trades, so nothing matches on add.
  auto& r = this->replay;
  r.on(add(kAapl, 1, 'S', 100, usd(150.00)));
  r.on(add(kAapl, 2, 'B', 100, usd(150.10)));
  EXPECT_EQ(this->book(kAapl).order_count(), 2u);
  EXPECT_EQ(this->book(kAapl).best_bid(), level(150.10));
  EXPECT_EQ(this->book(kAapl).best_ask(), level(150.00));
}

TYPED_TEST(ItchReplay, ExecutionsAndCancelsTakeSharesInPlace) {
  auto& r = this->replay;
  r.on(add(kAapl, 1, 'B', 100, usd(150.00)));
  r.on(add(kAapl, 2, 'B', 100, usd(150.00)));
  r.on(exec(kAapl, 1, 30));                // partial: keeps its place
  r.on(cancel(kAapl, 1, 20));              // partial cancel: keeps its place
  r.on(exec_at(kAapl, 2, 10, usd(149.98)));  // at another price, as in a cross
  const auto& b = this->book(kAapl);
  EXPECT_EQ(b.volume_at(Side::Buy, level(150.00)), 140u);
  EXPECT_EQ(b.order_count(), 2u);
  // Order 1 is still first in the queue: a sell sweeping 50 takes it whole.
  // Checked through the feed itself: executing all 50 of it removes it.
  r.on(exec(kAapl, 1, 50));
  EXPECT_EQ(b.order_count(), 1u);
  EXPECT_EQ(r.stats().executions, 2u);
  EXPECT_EQ(r.stats().executions_at_price, 1u);
  EXPECT_EQ(r.stats().cancels, 1u);
  EXPECT_EQ(r.stats().shares_executed, 90u);
  EXPECT_EQ(r.stats().shares_cancelled, 20u);
  EXPECT_EQ(r.stats().live_orders, 1u);
  EXPECT_EQ(r.stats().errors(), 0u);
}

TYPED_TEST(ItchReplay, DeleteAndFullCancelRemoveTheOrder) {
  auto& r = this->replay;
  r.on(add(kAapl, 1, 'S', 100, usd(150.30)));
  r.on(add(kAapl, 2, 'S', 100, usd(150.31)));
  r.on(del(kAapl, 1));
  r.on(cancel(kAapl, 2, 100));
  EXPECT_EQ(this->book(kAapl).order_count(), 0u);
  EXPECT_FALSE(this->book(kAapl).best_ask().has_value());
  EXPECT_EQ(r.stats().deletes, 1u);
  EXPECT_EQ(r.stats().live_orders, 0u);
  EXPECT_EQ(r.stats().errors(), 0u);
}

TYPED_TEST(ItchReplay, ReplaceMovesTheOrderAndKeepsItsSide) {
  auto& r = this->replay;
  r.on(add(kAapl, 1, 'B', 100, usd(150.00)));
  r.on(add(kAapl, 2, 'B', 100, usd(150.00)));
  r.on(replace(kAapl, 1, 10, 300, usd(150.05)));  // new ref, price and size
  const auto& b = this->book(kAapl);
  EXPECT_EQ(b.best_bid(), level(150.05));
  EXPECT_EQ(b.volume_at(Side::Buy, level(150.05)), 300u);
  EXPECT_EQ(b.volume_at(Side::Buy, level(150.00)), 100u);
  EXPECT_FALSE(b.contains(1));
  EXPECT_TRUE(b.contains(10));
  EXPECT_EQ(r.stats().replaces, 1u);
  EXPECT_EQ(r.stats().live_orders, 2u);
  // The new reference is the one later messages use.
  r.on(exec(kAapl, 10, 300));
  EXPECT_EQ(b.best_bid(), level(150.00));
  EXPECT_EQ(r.stats().errors(), 0u);
}

TYPED_TEST(ItchReplay, MessagesThatDoNotLandAreCountedNotApplied) {
  auto& r = this->replay;
  r.on(add(kAapl, 1, 'B', 100, usd(150.00)));
  r.on(add(kAapl, 1, 'B', 50, usd(150.00)));  // reference in use
  r.on(add(kAapl, 2, 'X', 50, usd(150.00)));  // no such side
  r.on(exec(kAapl, 99, 10));                  // unknown order
  r.on(exec(kMsft, 1, 10));                   // order 1 is AAPL's, not MSFT's
  r.on(del(kAapl, 99));
  r.on(replace(kAapl, 99, 5, 10, usd(150.00)));
  r.on(add(kAapl, 3, 'B', 100, usd(149.00)));
  r.on(replace(kAapl, 3, 1, 10, usd(149.50)));  // new reference in use
  const auto& s = r.stats();
  EXPECT_EQ(s.add_rejected, 1u);
  EXPECT_EQ(s.bad_side, 1u);
  EXPECT_EQ(s.unknown_order, 4u);
  EXPECT_EQ(s.replace_rejected, 1u);
  EXPECT_EQ(s.short_reduce, 0u);
  // None of them changed the books.
  EXPECT_EQ(this->book(kAapl).volume_at(Side::Buy, level(150.00)), 100u);
  EXPECT_EQ(this->book(kAapl).volume_at(Side::Buy, level(149.00)), 100u);
  EXPECT_EQ(s.live_orders, 2u);
  EXPECT_EQ(r.orders_on_books(), 2u);

  // An execution for more than is left takes the rest and is counted.
  r.on(exec(kAapl, 3, 150));
  EXPECT_EQ(r.stats().short_reduce, 1u);
  EXPECT_FALSE(this->book(kAapl).contains(3));
  EXPECT_EQ(r.stats().live_orders, 1u);
  EXPECT_EQ(r.orders_on_books(), 1u);
  EXPECT_EQ(r.stats().errors(), 8u);
}

TYPED_TEST(ItchReplay, SubPennyStubAndCentPricesShareABook) {
  auto& r = this->replay;
  r.on(add(kAapl, 1, 'B', 100, usd(150.00)));
  r.on(add(kAapl, 2, 'B', 100, 1));               // $0.0001 stub bid
  r.on(add(kAapl, 3, 'S', 100, usd(150.01)));
  r.on(add(kAapl, 4, 'S', 100, usd(199'999.99)));  // stub offer, the largest price
  const auto& b = this->book(kAapl);
  ASSERT_EQ(b.best_bid(), level(150.00));
  EXPECT_EQ(itch::level_price(*b.best_bid()), usd(150.00));
  r.on(del(kAapl, 1));
  r.on(del(kAapl, 3));
  EXPECT_EQ(b.best_bid(), 1);
  EXPECT_EQ(itch::level_price(*b.best_ask()), usd(199'999.99));
  EXPECT_EQ(r.stats().errors(), 0u);
}

TYPED_TEST(ItchReplay, PeakLiveOrdersAndItsTime) {
  auto& r = this->replay;
  r.on(add(kAapl, 1, 'B', 100, usd(150.00), 1'000));
  r.on(add(kAapl, 2, 'B', 100, usd(150.00), 2'000));
  r.on(add(kMsft, 3, 'S', 100, usd(105.00), 3'000));
  r.on(del(kAapl, 1));
  r.on(add(kAapl, 4, 'B', 100, usd(150.00), 5'000));  // back to 3: not a new peak
  r.on(del(kAapl, 2));
  EXPECT_EQ(r.stats().peak_live_orders, 3u);
  EXPECT_EQ(r.stats().peak_timestamp, 3'000u);
  EXPECT_EQ(r.stats().live_orders, 2u);
}

TYPED_TEST(ItchReplay, DirectoryNamesTheBooks) {
  auto& r = this->replay;
  itch::StockDirectory dir{hdr('R', kAapl), itch::Symbol{}};
  const char name[8] = {'A', 'A', 'P', 'L', ' ', ' ', ' ', ' '};
  std::copy(name, name + 8, dir.stock.chars.begin());
  r.on(dir);
  EXPECT_EQ(r.symbol(kAapl), "AAPL");
  EXPECT_EQ(r.symbol(kMsft), "");
}

TYPED_TEST(ItchReplay, ReplaceCanKeepThePlaceWhenOnlyTheSizeShrinks) {
  // The alternative rule tested against the real day (D-021): a replace at the
  // same price that does not add shares keeps the order's place.
  itch::Replay<TypeParam> r([] { return std::make_unique<TypeParam>(); }, itch::ReplacePriority::KeepIfSmallerSame);
  r.on(add(kAapl, 1, 'B', 100, usd(150.00)));
  r.on(add(kAapl, 2, 'B', 100, usd(150.00)));
  r.on(replace(kAapl, 1, 10, 60, usd(150.00)));  // smaller, same price: stays first
  const auto& b = *r.book(kAapl);
  EXPECT_EQ(b.order_info(10)->ahead, 0u);
  EXPECT_EQ(b.order_info(10)->remaining, 60u);
  EXPECT_EQ(b.volume_at(Side::Buy, level(150.00)), 160u);
  r.on(replace(kAapl, 10, 11, 60, usd(150.00)));  // same size: stays first
  EXPECT_EQ(b.order_info(11)->ahead, 0u);
  r.on(replace(kAapl, 11, 12, 70, usd(150.00)));  // larger: to the back
  EXPECT_EQ(b.order_info(12)->ahead, 1u);
  r.on(replace(kAapl, 2, 13, 50, usd(150.01)));  // new price: to that queue
  EXPECT_EQ(b.best_bid(), level(150.01));
  r.on(add(kAapl, 3, 'B', 100, usd(150.00)));
  r.on(replace(kAapl, 3, 12, 10, usd(150.00)));  // new reference in use: refused
  EXPECT_EQ(r.stats().replaces, 4u);
  EXPECT_EQ(r.stats().replaces_in_place, 2u);
  EXPECT_EQ(r.stats().replace_rejected, 1u);
  EXPECT_EQ(r.stats().live_orders, 3u);
  EXPECT_EQ(r.orders_on_books(), 3u);
}

TEST(ItchReplayWindow, SmallWindowsGiveTheSameBooks) {
  // The tool's --window option: a book with a 64-level window must end in the
  // same state as the map book, with stub quotes and a moving touch.
  itch::Replay<OrderBook> small([] { return std::make_unique<OrderBook>(64); });
  itch::Replay<MapOrderBook> ref;
  std::uint64_t ref_id = 1;
  auto both = [&](const auto& m) {
    small.on(m);
    ref.on(m);
  };
  for (int i = 0; i < 2'000; ++i) {
    const itch::Price4 mid = usd(50.00) + static_cast<itch::Price4>(i) * 100;  // climbs a cent per step
    both(add(kAapl, ref_id++, 'B', 100, mid - 100 * (i % 7)));
    both(add(kAapl, ref_id++, 'S', 100, mid + 100 * (1 + i % 5)));
    if (i % 50 == 0) {
      both(add(kAapl, ref_id++, 'S', 100, usd(199'999.99)));
      both(add(kAapl, ref_id++, 'B', 100, 1 + static_cast<itch::Price4>(i)));
    }
    if (i % 3 == 0) both(del(kAapl, ref_id - 2));
    if (i % 4 == 0) both(exec(kAapl, ref_id - 1, 40));
  }
  const auto& a = *small.book(kAapl);
  const auto& b = *ref.book(kAapl);
  EXPECT_GT(a.recenters(), 10u);
  EXPECT_EQ(a.order_count(), b.order_count());
  for (Side s : {Side::Buy, Side::Sell}) {
    EXPECT_EQ(a.depth(s, 100'000), b.depth(s, 100'000));
  }
  EXPECT_EQ(small.stats().errors(), 0u);
  EXPECT_EQ(ref.stats().errors(), 0u);
}

}  // namespace
