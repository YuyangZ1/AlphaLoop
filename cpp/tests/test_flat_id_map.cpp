// FlatIdMap must behave exactly like std::unordered_map for insert / find /
// erase. Unit cases pin down edge cases; a randomized run compares the two.

#include <gtest/gtest.h>

#include <random>
#include <unordered_map>
#include <vector>

#include "alphaloop/detail/flat_id_map.hpp"

using alphaloop::OrderId;
using alphaloop::detail::FlatIdMap;

TEST(FlatIdMap, InsertFindErase) {
  FlatIdMap m;
  EXPECT_EQ(m.find(7), nullptr);
  m.insert(7, 70);
  ASSERT_NE(m.find(7), nullptr);
  EXPECT_EQ(*m.find(7), 70u);
  EXPECT_EQ(m.size(), 1u);

  m.insert(7, 71);  // overwrite
  EXPECT_EQ(*m.find(7), 71u);
  EXPECT_EQ(m.size(), 1u);

  EXPECT_TRUE(m.erase(7));
  EXPECT_FALSE(m.erase(7));
  EXPECT_EQ(m.find(7), nullptr);
  EXPECT_EQ(m.size(), 0u);
}

TEST(FlatIdMap, KeyZeroIsAValidKey) {
  FlatIdMap m;
  m.insert(0, 5);
  ASSERT_NE(m.find(0), nullptr);
  EXPECT_EQ(*m.find(0), 5u);
  EXPECT_TRUE(m.erase(0));
}

TEST(FlatIdMap, GrowsAndKeepsAllEntries) {
  FlatIdMap m;
  for (OrderId k = 1; k <= 100'000; ++k) m.insert(k, static_cast<FlatIdMap::Value>(k * 3));
  EXPECT_EQ(m.size(), 100'000u);
  for (OrderId k = 1; k <= 100'000; ++k) {
    ASSERT_NE(m.find(k), nullptr) << k;
    ASSERT_EQ(*m.find(k), k * 3);
  }
}

// Erasing from the middle of long probe runs is where backward-shift deletion
// can go wrong; a high churn rate with a small live set exercises it heavily.
TEST(FlatIdMap, MatchesUnorderedMapUnderRandomChurn) {
  std::mt19937_64 rng(7);
  FlatIdMap m;
  std::unordered_map<OrderId, FlatIdMap::Value> ref;
  std::vector<OrderId> keys;
  OrderId next = 1;

  for (int step = 0; step < 500'000; ++step) {
    SCOPED_TRACE(step);
    const int roll = static_cast<int>(rng() % 100);
    if (roll < 50 || keys.empty()) {
      // Mix sequential ids with random 64-bit keys to vary probe patterns.
      const OrderId k = (rng() % 4 == 0) ? rng() : next++;
      const auto v = static_cast<FlatIdMap::Value>(rng());
      m.insert(k, v);
      if (!ref.count(k)) keys.push_back(k);
      ref[k] = v;
    } else if (roll < 90) {
      const std::size_t i = rng() % keys.size();
      const OrderId k = keys[i];
      ASSERT_EQ(m.erase(k), ref.erase(k) == 1);
      keys[i] = keys.back();
      keys.pop_back();
    } else {
      const OrderId k = (roll % 2 == 0 && !keys.empty()) ? keys[rng() % keys.size()] : rng();
      auto it = ref.find(k);
      FlatIdMap::Value* got = m.find(k);
      ASSERT_EQ(got != nullptr, it != ref.end());
      if (got) ASSERT_EQ(*got, it->second);
    }
    ASSERT_EQ(m.size(), ref.size());
  }
  for (const auto& [k, v] : ref) {
    ASSERT_NE(m.find(k), nullptr);
    ASSERT_EQ(*m.find(k), v);
  }
}
