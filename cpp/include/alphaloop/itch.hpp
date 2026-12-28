#pragma once

// NASDAQ TotalView-ITCH 5.0: decoding and framing.
//
// A sample file is a sequence of messages, each preceded by its length as a
// 2-byte big-endian integer. Every message starts with a 1-byte type, a
// 2-byte stock locate code, a 2-byte tracking number and a 6-byte timestamp
// (nanoseconds since midnight); all integers are big-endian and unsigned.
//
// The decoder reads the fields a book needs from the seven order messages
// (A, F, E, C, X, D, U), and the fields that describe the day (S, R, H, P, Q,
// B). Every other known type is checked for its length and passed on as a
// header only. An unknown type, or a known type with the wrong length, is an
// error: the stream is then out of step with the specification and nothing
// after it can be trusted.
//
// StreamParser cuts a byte stream into messages. Chunks may end anywhere,
// including inside a length prefix; a message split across chunks is
// reassembled, so the result does not depend on how the input was chunked.

#include <algorithm>
#include <array>
#include <cstddef>
#include <cstdint>
#include <cstring>
#include <stdexcept>
#include <string>
#include <string_view>
#include <vector>

namespace alphaloop::itch {

class ParseError : public std::runtime_error {
 public:
  using std::runtime_error::runtime_error;
};

// ---- Field decoding -----------------------------------------------------------

inline std::uint16_t be16(const std::uint8_t* p) {
  return static_cast<std::uint16_t>((p[0] << 8) | p[1]);
}
inline std::uint32_t be32(const std::uint8_t* p) {
  return (std::uint32_t{p[0]} << 24) | (std::uint32_t{p[1]} << 16) |
         (std::uint32_t{p[2]} << 8) | std::uint32_t{p[3]};
}
inline std::uint64_t be48(const std::uint8_t* p) {
  return (std::uint64_t{be16(p)} << 32) | be32(p + 2);
}
inline std::uint64_t be64(const std::uint8_t* p) {
  return (std::uint64_t{be32(p)} << 32) | be32(p + 4);
}

// An 8-character, space-padded stock symbol.
struct Symbol {
  std::array<char, 8> chars{};
  // The symbol without its padding.
  std::string_view view() const {
    std::size_t n = chars.size();
    while (n > 0 && chars[n - 1] == ' ') --n;
    return {chars.data(), n};
  }
};
inline Symbol symbol_at(const std::uint8_t* p) {
  Symbol s;
  std::memcpy(s.chars.data(), p, s.chars.size());
  return s;
}

// ---- Price levels ---------------------------------------------------------------

// ITCH prices carry 4 implied decimals. Reg NMS sets the tick at 1 cent for
// prices of $1 and above and at 1/100 cent below $1, so the book's levels are
// numbered: price itself below $1 (10,000 levels of $0.0001), then one level
// per cent. The mapping is exact both ways and keeps the order of prices.
inline constexpr std::uint32_t kSubPennyLimit = 10'000;  // $1.0000
inline constexpr std::uint32_t kCentTicks = 100;         // $0.01

// A price of $1 or more that is not a whole number of cents is not on the
// tick grid: an error, as it would collide with a neighbouring level.
inline std::int64_t level_index(std::uint32_t price4) {
  if (price4 < kSubPennyLimit) return price4;
  if ((price4 - kSubPennyLimit) % kCentTicks != 0) {
    throw ParseError("price " + std::to_string(price4) +
                     " is $1 or more but not a whole number of cents");
  }
  return kSubPennyLimit + (price4 - kSubPennyLimit) / kCentTicks;
}

inline std::uint32_t level_price(std::int64_t level) {
  if (level < 0) throw ParseError("negative price level");
  if (level < kSubPennyLimit) return static_cast<std::uint32_t>(level);
  const std::int64_t p = kSubPennyLimit + (level - kSubPennyLimit) * kCentTicks;
  if (p > 0xFFFFFFFFLL) throw ParseError("price level beyond the 4-byte price field");
  return static_cast<std::uint32_t>(p);
}

// ---- Messages -------------------------------------------------------------------

// Prices are integers with four implied decimals (Price(4) in the
// specification): 1500000 is $150.0000.
using Price4 = std::uint32_t;

struct Header {
  char type;
  std::uint16_t locate;
  std::uint16_t tracking;
  std::uint64_t timestamp;  // nanoseconds since midnight
};

struct SystemEvent {  // S
  Header h;
  char code;  // O, S, Q, M, E, C
};
struct StockDirectory {  // R
  Header h;
  Symbol stock;
  char issue_classification;  // e.g. C common stock, Q exchange-traded product
  char etp;                   // Y an exchange-traded product, N not, space unknown
};
struct TradingAction {  // H
  Header h;
  Symbol stock;
  char state;  // H halted, P paused, Q quotation only, T trading
};
struct AddOrder {  // A, and F with attribution
  Header h;
  std::uint64_t ref;
  char side;  // B or S
  std::uint32_t shares;
  Symbol stock;
  Price4 price;
  bool attributed;
};
struct OrderExecuted {  // E
  Header h;
  std::uint64_t ref;
  std::uint32_t shares;
  std::uint64_t match;
};
struct OrderExecutedWithPrice {  // C
  Header h;
  std::uint64_t ref;
  std::uint32_t shares;
  std::uint64_t match;
  bool printable;
  Price4 price;
};
struct OrderCancel {  // X: part of an order's shares removed
  Header h;
  std::uint64_t ref;
  std::uint32_t shares;
};
struct OrderDelete {  // D: the whole order removed
  Header h;
  std::uint64_t ref;
};
struct OrderReplace {  // U: old order removed, new one added under a new ref
  Header h;
  std::uint64_t old_ref;
  std::uint64_t new_ref;
  std::uint32_t shares;
  Price4 price;
};
struct Trade {  // P: a match against a non-displayed order; not on the book
  Header h;
  std::uint32_t shares;
  Symbol stock;
  Price4 price;
  std::uint64_t match;
};
struct CrossTrade {  // Q: the bulk print of an opening, closing or halt cross
  Header h;
  std::uint64_t shares;
  Symbol stock;
  Price4 price;
  std::uint64_t match;
  char cross_type;  // O, C, H, I
};
struct BrokenTrade {  // B
  Header h;
  std::uint64_t match;
};

// ---- Message lengths ----------------------------------------------------------

// Length of each message type, including the type byte; 0 for unknown types.
inline constexpr std::size_t message_length(char type) {
  switch (type) {
    case 'S': return 12;
    case 'R': return 39;
    case 'H': return 25;
    case 'Y': return 20;
    case 'L': return 26;
    case 'V': return 35;
    case 'W': return 12;
    case 'K': return 28;
    case 'J': return 35;
    case 'h': return 21;
    case 'A': return 36;
    case 'F': return 40;
    case 'E': return 31;
    case 'C': return 36;
    case 'X': return 23;
    case 'D': return 19;
    case 'U': return 35;
    case 'P': return 44;
    case 'Q': return 40;
    case 'B': return 19;
    case 'I': return 50;
    case 'N': return 20;
    case 'O': return 48;
    default: return 0;
  }
}

// The longest message type; a frame longer than this cannot be valid.
inline constexpr std::size_t kMaxMessageLength = 50;

inline std::string describe_type(char type) {
  const auto u = static_cast<unsigned char>(type);
  if (u >= 0x21 && u < 0x7f) return std::string("'") + type + "'";
  static const char* hex = "0123456789abcdef";
  return std::string("0x") + hex[u >> 4] + hex[u & 0xf];
}

// ---- Decoding one message ---------------------------------------------------------

// Decode one message (without its length prefix) and pass it to `handler`.
//
// The handler must provide, for each message struct above, a member
// `void on(const T&)`, and `void on_other(const Header&)` for the known types
// that are not decoded further. Throws ParseError for an unknown type or a
// length that does not match the type.
template <class Handler>
void decode(const std::uint8_t* m, std::size_t len, Handler& handler) {
  if (len == 0) throw ParseError("ITCH: empty message");
  const char type = static_cast<char>(m[0]);
  const std::size_t expected = message_length(type);
  if (expected == 0) throw ParseError("ITCH: unknown message type " + describe_type(type));
  if (len != expected) {
    throw ParseError("ITCH: message " + describe_type(type) + " has length " +
                     std::to_string(len) + ", expected " + std::to_string(expected));
  }
  const Header h{type, be16(m + 1), be16(m + 3), be48(m + 5)};
  switch (type) {
    case 'S': handler.on(SystemEvent{h, static_cast<char>(m[11])}); return;
    case 'R':
      handler.on(StockDirectory{h, symbol_at(m + 11), static_cast<char>(m[26]), static_cast<char>(m[33])});
      return;
    case 'H': handler.on(TradingAction{h, symbol_at(m + 11), static_cast<char>(m[19])}); return;
    case 'A':
    case 'F':
      handler.on(AddOrder{h, be64(m + 11), static_cast<char>(m[19]), be32(m + 20),
                          symbol_at(m + 24), be32(m + 32), type == 'F'});
      return;
    case 'E': handler.on(OrderExecuted{h, be64(m + 11), be32(m + 19), be64(m + 23)}); return;
    case 'C':
      handler.on(OrderExecutedWithPrice{h, be64(m + 11), be32(m + 19), be64(m + 23),
                                        m[31] == 'Y', be32(m + 32)});
      return;
    case 'X': handler.on(OrderCancel{h, be64(m + 11), be32(m + 19)}); return;
    case 'D': handler.on(OrderDelete{h, be64(m + 11)}); return;
    case 'U':
      handler.on(OrderReplace{h, be64(m + 11), be64(m + 19), be32(m + 27), be32(m + 31)});
      return;
    case 'P':
      handler.on(Trade{h, be32(m + 20), symbol_at(m + 24), be32(m + 32), be64(m + 36)});
      return;
    case 'Q':
      handler.on(CrossTrade{h, be64(m + 11), symbol_at(m + 19), be32(m + 27), be64(m + 31),
                            static_cast<char>(m[39])});
      return;
    case 'B': handler.on(BrokenTrade{h, be64(m + 11)}); return;
    default: handler.on_other(h); return;
  }
}

// ---- Framing a stream ---------------------------------------------------------------

// Cuts a byte stream of length-prefixed messages into messages.
//
// feed() may be called with chunks of any size; finish() must be called at
// the end of the stream and throws if it ends inside a message.
class StreamParser {
 public:
  // Number of messages decoded so far.
  std::uint64_t messages() const { return messages_; }
  // Number of bytes consumed so far, length prefixes included.
  std::uint64_t bytes() const { return bytes_; }

  template <class Handler>
  void feed(const std::uint8_t* data, std::size_t n, Handler& handler) {
    std::size_t i = 0;
    // Complete a frame carried over from the previous chunk.
    if (!carry_.empty()) {
      while (carry_.size() < 2 && i < n) carry_.push_back(data[i++]);
      if (carry_.size() < 2) return;
      const std::size_t frame = 2 + std::size_t{be16(carry_.data())};
      check_frame_length(frame - 2);
      const std::size_t take = std::min(frame - carry_.size(), n - i);
      carry_.insert(carry_.end(), data + i, data + i + take);
      i += take;
      if (carry_.size() < frame) return;
      emit(carry_.data() + 2, frame - 2, handler);
      carry_.clear();
    }
    // Whole frames straight from the chunk, without copying.
    while (n - i >= 2) {
      const std::size_t len = be16(data + i);
      check_frame_length(len);
      if (n - i < 2 + len) break;
      emit(data + i + 2, len, handler);
      i += 2 + len;
    }
    // Keep the start of a frame that continues in the next chunk.
    carry_.insert(carry_.end(), data + i, data + n);
    if (carry_.size() >= 2) check_frame_length(be16(carry_.data()));
  }

  // Throws if the stream ended inside a message.
  void finish() const {
    if (!carry_.empty()) {
      throw ParseError("ITCH: stream ends inside a message (" + std::to_string(carry_.size()) +
                       " bytes left after byte " + std::to_string(bytes_) + ")");
    }
  }

 private:
  void check_frame_length(std::size_t len) const {
    if (len == 0 || len > kMaxMessageLength) {
      throw ParseError("ITCH: frame length " + std::to_string(len) + " at byte " +
                       std::to_string(bytes_) + " is not a valid message length");
    }
  }

  template <class Handler>
  void emit(const std::uint8_t* m, std::size_t len, Handler& handler) {
    try {
      decode(m, len, handler);
    } catch (const ParseError& e) {
      throw ParseError(std::string(e.what()) + " (message " + std::to_string(messages_ + 1) +
                       ", byte " + std::to_string(bytes_) + ")");
    }
    ++messages_;
    bytes_ += 2 + len;
  }

  std::vector<std::uint8_t> carry_;
  std::uint64_t messages_ = 0;
  std::uint64_t bytes_ = 0;
};

}  // namespace alphaloop::itch
