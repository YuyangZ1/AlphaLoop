#pragma once

#include <cstddef>
#include <cstdint>
#include <vector>

#include "alphaloop/types.hpp"

namespace alphaloop::detail {

// Hash map from OrderId to a 32-bit value, stored in one flat array.
//
// Open addressing with linear probing; erase uses backward-shift deletion, so
// there are no tombstones and probe sequences never degrade over time.
// Capacity is a power of two and the load factor is kept at or below 1/2.
// Once grown to the working size, insert / find / erase do not allocate.
class FlatIdMap {
 public:
  using Value = std::uint32_t;

  FlatIdMap() { rehash(kMinCapacity); }

  std::size_t size() const { return size_; }

  // Pointer to the value for `key`, or nullptr if absent.
  Value* find(OrderId key) {
    for (std::size_t i = home(key);; i = next(i)) {
      Slot& s = slots_[i];
      if (!s.used) return nullptr;
      if (s.key == key) return &s.value;
    }
  }
  const Value* find(OrderId key) const {
    for (std::size_t i = home(key);; i = next(i)) {
      const Slot& s = slots_[i];
      if (!s.used) return nullptr;
      if (s.key == key) return &s.value;
    }
  }
  bool contains(OrderId key) const {
    for (std::size_t i = home(key);; i = next(i)) {
      const Slot& s = slots_[i];
      if (!s.used) return false;
      if (s.key == key) return true;
    }
  }

  // Insert or overwrite.
  void insert(OrderId key, Value value) {
    if (2 * (size_ + 1) > slots_.size()) rehash(slots_.size() * 2);
    for (std::size_t i = home(key);; i = next(i)) {
      Slot& s = slots_[i];
      if (!s.used) {
        s = Slot{key, value, true};
        ++size_;
        return;
      }
      if (s.key == key) {
        s.value = value;
        return;
      }
    }
  }

  // Remove `key`. Returns false if it was absent.
  bool erase(OrderId key) {
    std::size_t i = home(key);
    for (;; i = next(i)) {
      if (!slots_[i].used) return false;
      if (slots_[i].key == key) break;
    }
    // Backward shift: pull later entries of the probe run into the gap when
    // the gap lies between their home slot and their current slot.
    for (std::size_t j = next(i);; j = next(j)) {
      Slot& s = slots_[j];
      if (!s.used) break;
      const std::size_t dist_home_to_j = (j - home(s.key)) & mask_;
      const std::size_t dist_gap_to_j = (j - i) & mask_;
      if (dist_home_to_j >= dist_gap_to_j) {
        slots_[i] = s;
        i = j;
      }
    }
    slots_[i].used = false;
    --size_;
    return true;
  }

 private:
  static constexpr std::size_t kMinCapacity = 1024;

  struct Slot {
    OrderId key = 0;
    Value value = 0;
    bool used = false;
  };

  // splitmix64 finalizer: sequential ids spread evenly across slots.
  static std::uint64_t mix(std::uint64_t x) {
    x ^= x >> 30;
    x *= 0xbf58476d1ce4e5b9ULL;
    x ^= x >> 27;
    x *= 0x94d049bb133111ebULL;
    x ^= x >> 31;
    return x;
  }

  std::size_t home(OrderId key) const { return static_cast<std::size_t>(mix(key)) & mask_; }
  std::size_t next(std::size_t i) const { return (i + 1) & mask_; }

  void rehash(std::size_t capacity) {
    std::vector<Slot> old;
    old.swap(slots_);
    slots_.assign(capacity, Slot{});
    mask_ = capacity - 1;
    size_ = 0;
    for (const Slot& s : old) {
      if (s.used) insert(s.key, s.value);
    }
  }

  std::vector<Slot> slots_;
  std::size_t mask_ = 0;
  std::size_t size_ = 0;
};

}  // namespace alphaloop::detail
