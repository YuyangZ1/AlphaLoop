#pragma once

// Replaying an ITCH day into order books: one book per instrument.
//
// The feed reports what the exchange did, so nothing is matched here: an add
// rests as it is (book.add), an execution or a partial cancel takes shares off
// the order (book.reduce), a delete removes it (book.cancel), and a replace
// moves it to a new reference, price and size on the same side, at the back of
// the queue (book.replace). Prices become level indexes (itch::level_index):
// $0.0001 levels below $1, cent levels above.
//
// Every message must land: an order it names must be on that instrument's
// book, an execution or cancel may not take more shares than the order has, a
// new reference may not be in use. The feed is authoritative, so a message
// that does not land is counted, not thrown; a correct replay of a correct
// feed counts zero of each.
//
// Replay is a handler for itch::decode and itch::StreamParser. It is a
// template on the book type, so the same replay runs on OrderBook and on
// MapOrderBook.

#include <cstddef>
#include <cstdint>
#include <functional>
#include <memory>
#include <optional>
#include <string>
#include <vector>

#include "alphaloop/itch.hpp"
#include "alphaloop/types.hpp"

namespace alphaloop::itch {

struct ReplayStats {
  // Messages applied, by type.
  std::uint64_t adds = 0;                 // A and F
  std::uint64_t executions = 0;           // E
  std::uint64_t executions_at_price = 0;  // C
  std::uint64_t cancels = 0;              // X
  std::uint64_t deletes = 0;              // D
  std::uint64_t replaces = 0;             // U
  std::uint64_t replaces_in_place = 0;    // U that kept the order's place
  std::uint64_t shares_executed = 0;      // E and C
  std::uint64_t shares_cancelled = 0;     // X

  // Messages that did not land; all zero for a consistent feed.
  std::uint64_t add_rejected = 0;      // reference in use, zero shares
  std::uint64_t bad_side = 0;          // side neither B nor S
  std::uint64_t unknown_order = 0;     // E, C, X, D or U naming no live order
  std::uint64_t short_reduce = 0;      // E, C or X for more shares than left
  std::uint64_t replace_rejected = 0;  // U whose new reference is in use

  // Live orders over all books, kept message by message.
  std::uint64_t live_orders = 0;
  std::uint64_t peak_live_orders = 0;
  std::uint64_t peak_timestamp = 0;  // nanoseconds since midnight

  std::uint64_t errors() const {
    return add_rejected + bad_side + unknown_order + short_reduce + replace_rejected;
  }
};

// What a replace (U) does to the order's place in the queue.
enum class ReplacePriority : std::uint8_t {
  ToBack,             // always to the back of the new price's queue
  KeepIfSmallerSame,  // kept when the price is unchanged and the size not larger
};

template <class Book>
class Replay {
 public:
  using MakeBook = std::function<std::unique_ptr<Book>()>;

  explicit Replay(MakeBook make = [] { return std::make_unique<Book>(); },
                  ReplacePriority replace_priority = ReplacePriority::ToBack)
      : make_(std::move(make)), replace_priority_(replace_priority) {}

  // ---- Handler interface -------------------------------------------------------

  void on(const AddOrder& m) {
    Side side;
    if (m.side == 'B') {
      side = Side::Buy;
    } else if (m.side == 'S') {
      side = Side::Sell;
    } else {
      ++stats_.bad_side;
      return;
    }
    Book& b = book_for(m.h.locate);
    if (!b.add(m.ref, side, level_index(m.price), m.shares)) {
      ++stats_.add_rejected;
      return;
    }
    ++stats_.adds;
    if (++stats_.live_orders > stats_.peak_live_orders) {
      stats_.peak_live_orders = stats_.live_orders;
      stats_.peak_timestamp = m.h.timestamp;
    }
  }
  void on(const OrderExecuted& m) {
    if (reduce(m.h.locate, m.ref, m.shares)) {
      ++stats_.executions;
      stats_.shares_executed += m.shares;
    }
  }
  void on(const OrderExecutedWithPrice& m) {
    if (reduce(m.h.locate, m.ref, m.shares)) {
      ++stats_.executions_at_price;
      stats_.shares_executed += m.shares;
    }
  }
  void on(const OrderCancel& m) {
    if (reduce(m.h.locate, m.ref, m.shares)) {
      ++stats_.cancels;
      stats_.shares_cancelled += m.shares;
    }
  }
  void on(const OrderDelete& m) {
    Book* b = existing(m.h.locate);
    if (b == nullptr || !b->cancel(m.ref)) {
      ++stats_.unknown_order;
      return;
    }
    ++stats_.deletes;
    --stats_.live_orders;
  }
  void on(const OrderReplace& m) {
    Book* b = existing(m.h.locate);
    if (b == nullptr || !b->contains(m.old_ref)) {
      ++stats_.unknown_order;
      return;
    }
    const Price price = level_index(m.price);
    if (replace_priority_ == ReplacePriority::KeepIfSmallerSame) {
      const std::optional<OrderInfo> info = b->order_info(m.old_ref);
      if (info->price == price && m.shares > 0 && m.shares <= info->remaining) {
        if (!b->rename(m.old_ref, m.new_ref)) {
          ++stats_.replace_rejected;
          return;
        }
        b->reduce(m.new_ref, info->remaining - m.shares);
        ++stats_.replaces;
        ++stats_.replaces_in_place;
        return;
      }
    }
    if (!b->replace(m.old_ref, m.new_ref, price, m.shares)) {
      ++stats_.replace_rejected;
      return;
    }
    ++stats_.replaces;
  }
  void on(const StockDirectory& m) { symbols_[m.h.locate] = std::string(m.stock.view()); }
  template <class T>
  void on(const T&) {}
  void on_other(const Header&) {}

  // ---- Results -----------------------------------------------------------------

  const ReplayStats& stats() const { return stats_; }

  // The book of a locate code, or nullptr if it never had an order.
  const Book* book(std::uint16_t locate) const { return books_[locate].get(); }
  const std::string& symbol(std::uint16_t locate) const { return symbols_[locate]; }
  std::size_t book_count() const { return book_count_; }

  // Orders on all books, counted book by book; equals stats().live_orders
  // when the replay's own count is right.
  std::uint64_t orders_on_books() const {
    std::uint64_t n = 0;
    for (const auto& b : books_) {
      if (b) n += b->order_count();
    }
    return n;
  }

  template <class F>
  void for_each_book(F&& f) const {
    for (std::size_t i = 0; i < books_.size(); ++i) {
      if (books_[i]) f(static_cast<std::uint16_t>(i), *books_[i]);
    }
  }

 private:
  Book& book_for(std::uint16_t locate) {
    auto& slot = books_[locate];
    if (!slot) {
      slot = make_();
      ++book_count_;
    }
    return *slot;
  }
  Book* existing(std::uint16_t locate) { return books_[locate].get(); }

  // Take `shares` off an order; false (and counted) if it does not land.
  bool reduce(std::uint16_t locate, std::uint64_t ref, std::uint32_t shares) {
    Book* b = existing(locate);
    if (b == nullptr || !b->contains(ref)) {
      ++stats_.unknown_order;
      return false;
    }
    const Quantity before = b->order_count();
    const Quantity taken = b->reduce(ref, shares);
    if (taken != shares) {
      // The order had fewer shares than the message names; reduce took what
      // was left and removed it.
      ++stats_.short_reduce;
      --stats_.live_orders;
      return false;
    }
    if (b->order_count() < before) --stats_.live_orders;
    return true;
  }

  MakeBook make_;
  ReplacePriority replace_priority_;
  std::vector<std::unique_ptr<Book>> books_ = std::vector<std::unique_ptr<Book>>(65'536);
  std::vector<std::string> symbols_ = std::vector<std::string>(65'536);
  std::size_t book_count_ = 0;
  ReplayStats stats_;
};

}  // namespace alphaloop::itch
