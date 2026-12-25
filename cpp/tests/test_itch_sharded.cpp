// Tests for the sharded ITCH replay (itch_sharded.hpp): the books split by
// instrument across threads must end every instrument in the same state, and
// pass it through the same top-of-book states, as the single-threaded replay.
// Typed: every case runs on both books. The CI ThreadSanitizer job runs this
// file.

#include <gtest/gtest.h>

#include <algorithm>
#include <cstdint>
#include <random>
#include <string>
#include <thread>
#include <unordered_map>
#include <utility>
#include <vector>

#include "alphaloop/itch.hpp"
#include "alphaloop/itch_replay.hpp"
#include "alphaloop/itch_sharded.hpp"
#include "alphaloop/map_order_book.hpp"
#include "alphaloop/order_book.hpp"

namespace {

namespace itch = alphaloop::itch;
using alphaloop::MapOrderBook;
using alphaloop::OrderBook;
using alphaloop::Side;
using itch::BookEvent;

itch::Header hdr(char type, std::uint16_t locate, std::uint64_t ts) { return itch::Header{type, locate, 0, ts}; }

// A random day: adds, executions, cancels, deletes and replaces over a few
// dozen instruments with very different activity, prices near $20 (cent
// levels) and near $0.50 (sub-penny levels), and a few messages that do not
// land (unknown order, bad side, a cancel for too many shares, a replace to a
// reference in use), so the error counts take part too. Orders are left on
// the books at the end.
std::vector<BookEvent> random_day(std::uint32_t seed, std::size_t messages) {
  std::mt19937_64 rng(seed);
  struct Live {
    std::uint16_t locate;
    std::uint32_t shares;
  };
  const std::vector<std::uint16_t> locates = {1, 2, 3, 5, 8, 13, 21, 34, 55, 89, 144, 233, 377, 610, 987, 1597,
                                              2584, 4181, 6765, 10946, 17711, 28657, 46368, 65535};
  // Activity falls off with the index: the first instruments take most of
  // the day, as on a real one.
  std::vector<double> weights;
  for (std::size_t i = 0; i < locates.size(); ++i) weights.push_back(1.0 / static_cast<double>((i + 1) * (i + 1)));
  std::discrete_distribution<std::size_t> pick_locate(weights.begin(), weights.end());

  std::vector<BookEvent> out;
  std::unordered_map<std::uint64_t, Live> live;
  std::vector<std::uint64_t> refs;  // live references, in no order
  std::uint64_t next_ref = 1;
  std::uint64_t ts = 34'200'000'000'000ULL;

  auto take_random_live = [&](bool remove) -> std::pair<std::uint64_t, Live> {
    const std::size_t i = rng() % refs.size();
    const std::uint64_t ref = refs[i];
    const Live l = live.at(ref);
    if (remove) {
      refs[i] = refs.back();
      refs.pop_back();
      live.erase(ref);
    }
    return {ref, l};
  };

  while (out.size() < messages) {
    ts += 1 + rng() % 1000;
    const unsigned r = static_cast<unsigned>(rng() % 100);
    if (refs.size() < 20 || r < 40) {
      const std::uint16_t loc = locates[pick_locate(rng)];
      const bool cheap = loc % 3 == 0;
      const std::uint32_t base = cheap ? 5'000 : 200'000;  // $0.50 or $20.00 in Price(4)
      const std::uint32_t step = cheap ? 1 : 100;
      const char side = rng() % 2 ? 'B' : 'S';
      const std::uint32_t price = side == 'B' ? base - step * static_cast<std::uint32_t>(rng() % 20)
                                              : base + step * static_cast<std::uint32_t>(1 + rng() % 20);
      const std::uint32_t shares = 100 * static_cast<std::uint32_t>(1 + rng() % 10);
      const std::uint64_t ref = next_ref++;
      out.emplace_back(itch::AddOrder{hdr('A', loc, ts), ref, side, shares, itch::Symbol{}, price, false});
      live[ref] = Live{loc, shares};
      refs.push_back(ref);
    } else if (r < 55) {
      auto [ref, l] = take_random_live(false);
      const std::uint32_t n = 1 + static_cast<std::uint32_t>(rng() % l.shares);
      if (rng() % 2) {
        out.emplace_back(itch::OrderExecuted{hdr('E', l.locate, ts), ref, n, 0});
      } else {
        out.emplace_back(itch::OrderExecutedWithPrice{hdr('C', l.locate, ts), ref, n, 0, true, 200'000});
      }
      if (n == l.shares) {
        live.erase(ref);
        refs.erase(std::find(refs.begin(), refs.end(), ref));
      } else {
        live[ref].shares -= n;
      }
    } else if (r < 65) {
      auto [ref, l] = take_random_live(false);
      if (l.shares > 1) {
        const std::uint32_t n = 1 + static_cast<std::uint32_t>(rng() % (l.shares - 1));
        out.emplace_back(itch::OrderCancel{hdr('X', l.locate, ts), ref, n});
        live[ref].shares -= n;
      }
    } else if (r < 82) {
      auto [ref, l] = take_random_live(true);
      out.emplace_back(itch::OrderDelete{hdr('D', l.locate, ts), ref});
    } else if (r < 97) {
      auto [ref, l] = take_random_live(true);
      const std::uint64_t new_ref = next_ref++;
      const std::uint32_t shares = 100 * static_cast<std::uint32_t>(1 + rng() % 10);
      const std::uint32_t price = l.locate % 3 == 0 ? 4'990 + static_cast<std::uint32_t>(rng() % 5)
                                                    : 199'000 + 100 * static_cast<std::uint32_t>(rng() % 5);
      out.emplace_back(itch::OrderReplace{hdr('U', l.locate, ts), ref, new_ref, shares, price});
      live[new_ref] = Live{l.locate, shares};
      refs.push_back(new_ref);
    } else {
      // Messages that do not land.
      const std::uint16_t loc = locates[pick_locate(rng)];
      switch (rng() % 4) {
        case 0:
          out.emplace_back(itch::OrderDelete{hdr('D', loc, ts), 999'000'000 + rng() % 1000});
          break;
        case 1:
          out.emplace_back(itch::AddOrder{hdr('A', loc, ts), next_ref++, 'Z', 100, itch::Symbol{}, 200'000, false});
          break;
        case 2: {
          auto [ref, l] = take_random_live(true);
          out.emplace_back(itch::OrderCancel{hdr('X', l.locate, ts), ref, l.shares + 100});
          break;
        }
        default: {
          auto [ref, l] = take_random_live(false);
          auto [other, o] = take_random_live(false);
          if (other != ref) out.emplace_back(itch::OrderReplace{hdr('U', l.locate, ts), ref, other, 100, 200'000});
          break;
        }
      }
    }
  }
  return out;
}

// Messages per locate code, for a balanced plan.
std::vector<std::uint64_t> count_messages(const std::vector<BookEvent>& day) {
  std::vector<std::uint64_t> n(itch::kLocates, 0);
  for (const BookEvent& e : day) ++n[itch::locate_of(e)];
  return n;
}

// The single-threaded replay, traced: the reference every sharded run must
// match.
template <class Book>
struct Reference {
  itch::Replay<Book> replay;
  itch::BookTrace trace;
  explicit Reference(const std::vector<BookEvent>& day) {
    for (const BookEvent& e : day) itch::apply_event(replay, &trace, e);
  }
};

void expect_same_counts(const itch::ReplayStats& got, const itch::ReplayStats& want) {
  EXPECT_EQ(got.adds, want.adds);
  EXPECT_EQ(got.executions, want.executions);
  EXPECT_EQ(got.executions_at_price, want.executions_at_price);
  EXPECT_EQ(got.cancels, want.cancels);
  EXPECT_EQ(got.deletes, want.deletes);
  EXPECT_EQ(got.replaces, want.replaces);
  EXPECT_EQ(got.replaces_in_place, want.replaces_in_place);
  EXPECT_EQ(got.shares_executed, want.shares_executed);
  EXPECT_EQ(got.shares_cancelled, want.shares_cancelled);
  EXPECT_EQ(got.add_rejected, want.add_rejected);
  EXPECT_EQ(got.bad_side, want.bad_side);
  EXPECT_EQ(got.unknown_order, want.unknown_order);
  EXPECT_EQ(got.short_reduce, want.short_reduce);
  EXPECT_EQ(got.replace_rejected, want.replace_rejected);
  EXPECT_EQ(got.live_orders, want.live_orders);
}

// Every instrument: same trace, same message count, same final depth.
template <class Book>
void expect_same_books(const itch::ShardedReplay<Book>& got, const Reference<Book>& want) {
  expect_same_counts(got.stats(), want.replay.stats());
  EXPECT_EQ(got.book_count(), want.replay.book_count());
  EXPECT_EQ(got.orders_on_books(), want.replay.orders_on_books());
  std::size_t traced = 0;
  for (std::size_t l = 0; l < itch::kLocates; ++l) {
    const auto loc = static_cast<std::uint16_t>(l);
    ASSERT_EQ(got.trace_count(loc), want.trace.count(loc)) << "locate " << l;
    ASSERT_EQ(got.trace_hash(loc), want.trace.hash(loc)) << "locate " << l;
    traced += want.trace.count(loc) > 0;
    const Book* g = got.book(loc);
    const Book* w = want.replay.book(loc);
    ASSERT_EQ(g == nullptr, w == nullptr) << "locate " << l;
    if (w != nullptr) {
      EXPECT_EQ(g->depth(Side::Buy, 1'000), w->depth(Side::Buy, 1'000)) << "locate " << l;
      EXPECT_EQ(g->depth(Side::Sell, 1'000), w->depth(Side::Sell, 1'000)) << "locate " << l;
    }
  }
  EXPECT_GT(traced, 10u);
}

std::vector<itch::ShardPlan> plans(const std::vector<BookEvent>& day) {
  std::vector<itch::ShardPlan> out;
  for (std::size_t n : {1, 2, 3, 4, 8}) {
    out.push_back(itch::ShardPlan::round_robin(n));
    out.push_back(itch::ShardPlan::balanced(count_messages(day), n));
  }
  return out;
}

template <class Book>
class ItchSharded : public ::testing::Test {};
using Books = ::testing::Types<MapOrderBook, OrderBook>;
TYPED_TEST_SUITE(ItchSharded, Books);

TYPED_TEST(ItchSharded, TheRandomDayExercisesEveryPath) {
  const auto day = random_day(7, 60'000);
  const Reference<TypeParam> ref(day);
  const auto& s = ref.replay.stats();
  EXPECT_GT(s.adds, 0u);
  EXPECT_GT(s.executions, 0u);
  EXPECT_GT(s.executions_at_price, 0u);
  EXPECT_GT(s.cancels, 0u);
  EXPECT_GT(s.deletes, 0u);
  EXPECT_GT(s.replaces, 0u);
  EXPECT_GT(s.unknown_order, 0u);
  EXPECT_GT(s.bad_side, 0u);
  EXPECT_GT(s.short_reduce, 0u);
  EXPECT_GT(s.replace_rejected, 0u);
  EXPECT_GT(ref.replay.orders_on_books(), 0u);
}

TYPED_TEST(ItchSharded, RoutedOnOneThreadMatchesTheSingleReplay) {
  const auto day = random_day(11, 40'000);
  const Reference<TypeParam> ref(day);
  for (const auto& plan : plans(day)) {
    SCOPED_TRACE(plan.shards);
    itch::ShardedReplay<TypeParam> sharded(plan, [] { return std::make_unique<TypeParam>(); }, true);
    for (const BookEvent& e : day) sharded.apply(e);
    expect_same_books(sharded, ref);
  }
}

TYPED_TEST(ItchSharded, ParallelChunksMatchTheSingleReplay) {
  const auto day = random_day(23, 60'000);
  const Reference<TypeParam> ref(day);
  for (const auto& plan : plans(day)) {
    SCOPED_TRACE(plan.shards);
    itch::ShardedReplay<TypeParam> sharded(plan, [] { return std::make_unique<TypeParam>(); }, true);
    // Uneven chunks, so a chunk boundary falls anywhere in an instrument's
    // messages.
    std::size_t at = 0, len = 997;
    while (at < day.size()) {
      std::vector<std::vector<BookEvent>> per_shard(plan.shards);
      const std::size_t end = std::min(day.size(), at + len);
      for (std::size_t i = at; i < end; ++i) per_shard[sharded.shard_of(itch::locate_of(day[i]))].push_back(day[i]);
      sharded.apply_parallel(per_shard);
      at = end;
      len = len * 3 % 7919 + 1;
    }
    expect_same_books(sharded, ref);
    std::uint64_t events = 0;
    for (std::size_t i = 0; i < plan.shards; ++i) events += sharded.shard(i).events;
    EXPECT_EQ(events, day.size());
  }
}

TYPED_TEST(ItchSharded, PipelineMatchesTheSingleReplay) {
  const auto day = random_day(31, 60'000);
  const Reference<TypeParam> ref(day);
  for (const auto& plan : plans(day)) {
    // Batches of one message and queues of one batch make the decoder and
    // the workers wait on each other all the time; larger ones, rarely.
    for (auto [batch, queue] : {std::pair<std::size_t, std::size_t>{1, 1}, {7, 2}, {4096, 8}}) {
      SCOPED_TRACE(std::to_string(plan.shards) + " shards, batch " + std::to_string(batch));
      itch::ShardedReplay<TypeParam> sharded(plan, [] { return std::make_unique<TypeParam>(); }, true);
      {
        itch::ShardPipeline<TypeParam> pipe(sharded, batch, queue);
        for (const BookEvent& e : day) std::visit([&](const auto& m) { pipe.on(m); }, e);
        pipe.finish();
      }
      expect_same_books(sharded, ref);
    }
  }
}

TYPED_TEST(ItchSharded, PipelineDecodesARealByteStream) {
  // End to end through StreamParser: messages framed as in a sample file,
  // with non-book messages in between that the pipeline must skip.
  std::vector<std::uint8_t> bytes;
  auto put = [&](std::initializer_list<std::uint8_t> msg) {
    bytes.push_back(0);
    bytes.push_back(static_cast<std::uint8_t>(msg.size()));
    bytes.insert(bytes.end(), msg.begin(), msg.end());
  };
  auto be = [](std::uint64_t v, int n) {
    std::vector<std::uint8_t> out;
    for (int i = n - 1; i >= 0; --i) out.push_back(static_cast<std::uint8_t>(v >> (8 * i)));
    return out;
  };
  auto add_msg = [&](std::uint16_t loc, std::uint64_t ref, char side, std::uint32_t shares, std::uint32_t price) {
    std::vector<std::uint8_t> m = {'A'};
    for (auto v : {be(loc, 2), be(0, 2), be(1, 6), be(ref, 8)}) m.insert(m.end(), v.begin(), v.end());
    m.push_back(static_cast<std::uint8_t>(side));
    for (auto v : {be(shares, 4)}) m.insert(m.end(), v.begin(), v.end());
    for (char c : std::string("TEST    ")) m.push_back(static_cast<std::uint8_t>(c));
    for (auto v : {be(price, 4)}) m.insert(m.end(), v.begin(), v.end());
    bytes.push_back(0);
    bytes.push_back(static_cast<std::uint8_t>(m.size()));
    bytes.insert(bytes.end(), m.begin(), m.end());
  };
  // System event 'O' (start of messages): type, locate, tracking, timestamp, code.
  put({'S', 0, 0, 0, 0, 0, 0, 0, 0, 0, 1, 'O'});
  for (std::uint64_t ref = 1; ref <= 50; ++ref) {
    add_msg(static_cast<std::uint16_t>(1 + ref % 5), ref, ref % 2 ? 'B' : 'S', 100,
            ref % 2 ? 199'900u : 200'100u);
  }
  put({'S', 0, 0, 0, 0, 0, 0, 0, 0, 0, 2, 'C'});

  itch::Replay<TypeParam> single;
  itch::StreamParser p1;
  p1.feed(bytes.data(), bytes.size(), single);
  p1.finish();

  itch::ShardedReplay<TypeParam> sharded(itch::ShardPlan::round_robin(3));
  {
    itch::ShardPipeline<TypeParam> pipe(sharded, 4, 1);
    itch::StreamParser p2;
    // Fed a few bytes at a time, as read_stream would in larger pieces.
    for (std::size_t at = 0; at < bytes.size(); at += 13) p2.feed(bytes.data() + at, std::min<std::size_t>(13, bytes.size() - at), pipe);
    p2.finish();
    pipe.finish();
  }
  EXPECT_EQ(sharded.stats().adds, 50u);
  EXPECT_EQ(sharded.book_count(), single.book_count());
  for (std::uint16_t loc = 1; loc <= 5; ++loc) {
    EXPECT_EQ(sharded.book(loc)->depth(Side::Buy, 10), single.book(loc)->depth(Side::Buy, 10));
    EXPECT_EQ(sharded.book(loc)->depth(Side::Sell, 10), single.book(loc)->depth(Side::Sell, 10));
  }
}

TYPED_TEST(ItchSharded, TheTraceSeesOrderWithinAnInstrument) {
  // The check must be able to fail: swapping two messages of one instrument
  // changes its trace, even where the book ends the same.
  const auto loc = std::uint16_t{9};
  std::vector<BookEvent> a = {
      itch::AddOrder{hdr('A', loc, 1), 1, 'B', 100, itch::Symbol{}, 199'900, false},
      itch::AddOrder{hdr('A', loc, 2), 2, 'B', 100, itch::Symbol{}, 200'000, false},
  };
  std::vector<BookEvent> b = {a[1], a[0]};
  const Reference<TypeParam> ra(a), rb(b);
  EXPECT_EQ(ra.replay.book(loc)->depth(Side::Buy, 10), rb.replay.book(loc)->depth(Side::Buy, 10));
  EXPECT_NE(ra.trace.hash(loc), rb.trace.hash(loc));
}

TEST(ShardPlan, RoundRobinIsLocateModuloShards) {
  const auto p = itch::ShardPlan::round_robin(3);
  EXPECT_EQ(p.shards, 3u);
  EXPECT_EQ(p.shard_of[0], 0);
  EXPECT_EQ(p.shard_of[4], 1);
  EXPECT_EQ(p.shard_of[65'535], 65'535 % 3);
  EXPECT_THROW(itch::ShardPlan::round_robin(0), std::invalid_argument);
  EXPECT_THROW(itch::ShardPlan::round_robin(257), std::invalid_argument);
}

TEST(ShardPlan, BalancedPutsTheLargestFirstOnTheLeastLoaded) {
  std::vector<std::uint64_t> n(itch::kLocates, 0);
  // Two shards, counts 10, 8, 7, 5, 4: 10 → A, 8 → B, 7 → B (8 < 10), 5 → A,
  // 4 → A or B at 15 each: the lower shard.
  n[100] = 10;
  n[200] = 8;
  n[300] = 7;
  n[400] = 5;
  n[500] = 4;
  const auto p = itch::ShardPlan::balanced(n, 2);
  EXPECT_EQ(p.shard_of[100], 0);
  EXPECT_EQ(p.shard_of[200], 1);
  EXPECT_EQ(p.shard_of[300], 1);
  EXPECT_EQ(p.shard_of[400], 0);
  EXPECT_EQ(p.shard_of[500], 0);
  EXPECT_EQ(p.load(n), (std::vector<std::uint64_t>{19, 15}));
  // Locate codes with no messages are spread round robin.
  EXPECT_EQ(p.shard_of[7], 1);
  EXPECT_THROW(itch::ShardPlan::balanced(std::vector<std::uint64_t>(10), 2), std::invalid_argument);
}

TEST(ShardPlan, BalancedEvensOutASkewedDay) {
  const auto day = random_day(5, 50'000);
  const auto n = count_messages(day);
  for (std::size_t shards : {2, 4, 8}) {
    const auto rr = itch::ShardPlan::round_robin(shards).load(n);
    const auto bal = itch::ShardPlan::balanced(n, shards).load(n);
    const auto top = *std::max_element(n.begin(), n.end());
    const auto mean = day.size() / shards;
    // Greedy largest-first: no shard is more than one instrument over the mean.
    EXPECT_LE(*std::max_element(bal.begin(), bal.end()), mean + top) << shards;
    EXPECT_LE(*std::max_element(bal.begin(), bal.end()), *std::max_element(rr.begin(), rr.end())) << shards;
  }
}

TEST(BatchQueue, HandsOverEveryBatchInOrderAcrossThreads) {
  itch::BatchQueue q(1);
  constexpr int kBatches = 2'000;
  std::vector<std::uint64_t> seen;
  std::thread consumer([&] {
    std::vector<BookEvent> b;
    while (q.pop(b)) seen.push_back(std::get<itch::OrderDelete>(b.at(0)).ref);
  });
  for (int i = 0; i < kBatches; ++i) {
    q.push(std::vector<BookEvent>{itch::OrderDelete{hdr('D', 1, 0), static_cast<std::uint64_t>(i)}});
  }
  q.close();
  consumer.join();
  ASSERT_EQ(seen.size(), static_cast<std::size_t>(kBatches));
  for (int i = 0; i < kBatches; ++i) EXPECT_EQ(seen[i], static_cast<std::uint64_t>(i));
  EXPECT_THROW(itch::BatchQueue(0), std::invalid_argument);
}

}  // namespace
