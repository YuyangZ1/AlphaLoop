// Tests for the ITCH 5.0 decoder, the stream framing and the file reader.
//
// Messages are built byte by byte from the specification's tables by the
// encoder below, so the tests need no sample file and run in CI.

#include <gtest/gtest.h>
#include <zlib.h>

#include <algorithm>
#include <cstdio>
#include <filesystem>
#include <random>
#include <string>
#include <type_traits>
#include <variant>
#include <vector>

#include "alphaloop/itch.hpp"
#include "alphaloop/itch_file.hpp"

namespace itch = alphaloop::itch;
using Bytes = std::vector<std::uint8_t>;

namespace {

// ---- Encoder ----------------------------------------------------------------------

struct Writer {
  Bytes b;
  Writer& u8(std::uint8_t v) { b.push_back(v); return *this; }
  Writer& ch(char c) { return u8(static_cast<std::uint8_t>(c)); }
  Writer& be(std::uint64_t v, int bytes) {
    for (int i = bytes - 1; i >= 0; --i) b.push_back(static_cast<std::uint8_t>(v >> (8 * i)));
    return *this;
  }
  Writer& alpha(const std::string& s, std::size_t width) {
    for (std::size_t i = 0; i < width; ++i) ch(i < s.size() ? s[i] : ' ');
    return *this;
  }
  // Type, locate, tracking and timestamp: the 11 bytes every message starts with.
  Writer& header(char type, std::uint16_t locate, std::uint64_t ts, std::uint16_t tracking = 0) {
    return ch(type).be(locate, 2).be(tracking, 2).be(ts, 6);
  }
};

Bytes system_event(char code, std::uint64_t ts) { return Writer{}.header('S', 0, ts).ch(code).b; }
// Issue classification at byte 26 and the ETP flag at byte 33; the other
// fields (market category, lot size ...) are not decoded.
Bytes stock_directory(std::uint16_t locate, const std::string& stock, char issue = 'C', char etp = 'N') {
  Writer w;
  w.header('R', locate, 1).alpha(stock, 8);
  while (w.b.size() < 39) w.ch(' ');
  w.b[26] = static_cast<std::uint8_t>(issue);
  w.b[33] = static_cast<std::uint8_t>(etp);
  return w.b;
}
Bytes trading_action(std::uint16_t locate, const std::string& stock, char state) {
  return Writer{}.header('H', locate, 2).alpha(stock, 8).ch(state).ch(' ').alpha("", 4).b;
}
Bytes add_order(std::uint16_t locate, std::uint64_t ref, char side, std::uint32_t shares,
                const std::string& stock, std::uint32_t price, std::uint64_t ts = 3) {
  return Writer{}.header('A', locate, ts).be(ref, 8).ch(side).be(shares, 4).alpha(stock, 8).be(price, 4).b;
}
Bytes add_order_mpid(std::uint16_t locate, std::uint64_t ref, char side, std::uint32_t shares,
                     const std::string& stock, std::uint32_t price, const std::string& mpid) {
  return Writer{}.header('F', locate, 4).be(ref, 8).ch(side).be(shares, 4).alpha(stock, 8).be(price, 4)
      .alpha(mpid, 4).b;
}
Bytes executed(std::uint16_t locate, std::uint64_t ref, std::uint32_t shares, std::uint64_t match) {
  return Writer{}.header('E', locate, 5).be(ref, 8).be(shares, 4).be(match, 8).b;
}
Bytes executed_with_price(std::uint16_t locate, std::uint64_t ref, std::uint32_t shares,
                          std::uint64_t match, char printable, std::uint32_t price) {
  return Writer{}.header('C', locate, 6).be(ref, 8).be(shares, 4).be(match, 8).ch(printable).be(price, 4).b;
}
Bytes cancel(std::uint16_t locate, std::uint64_t ref, std::uint32_t shares) {
  return Writer{}.header('X', locate, 7).be(ref, 8).be(shares, 4).b;
}
Bytes del(std::uint16_t locate, std::uint64_t ref) { return Writer{}.header('D', locate, 8).be(ref, 8).b; }
Bytes replace(std::uint16_t locate, std::uint64_t old_ref, std::uint64_t new_ref, std::uint32_t shares,
              std::uint32_t price) {
  return Writer{}.header('U', locate, 9).be(old_ref, 8).be(new_ref, 8).be(shares, 4).be(price, 4).b;
}
Bytes trade(std::uint16_t locate, std::uint32_t shares, const std::string& stock, std::uint32_t price,
            std::uint64_t match) {
  return Writer{}.header('P', locate, 10).be(0, 8).ch('B').be(shares, 4).alpha(stock, 8).be(price, 4)
      .be(match, 8).b;
}
Bytes cross(std::uint16_t locate, std::uint64_t shares, const std::string& stock, std::uint32_t price,
            std::uint64_t match, char type) {
  return Writer{}.header('Q', locate, 11).be(shares, 8).alpha(stock, 8).be(price, 4).be(match, 8).ch(type).b;
}
Bytes broken(std::uint16_t locate, std::uint64_t match) { return Writer{}.header('B', locate, 12).be(match, 8).b; }
// A known type the decoder does not look into, padded to its length.
Bytes other(char type) {
  Writer w;
  w.header(type, 1, 13);
  while (w.b.size() < itch::message_length(type)) w.u8(0);
  return w.b;
}

// Prefix each message with its 2-byte length and concatenate.
Bytes frame(const std::vector<Bytes>& messages) {
  Bytes out;
  for (const auto& m : messages) {
    out.push_back(static_cast<std::uint8_t>(m.size() >> 8));
    out.push_back(static_cast<std::uint8_t>(m.size()));
    out.insert(out.end(), m.begin(), m.end());
  }
  return out;
}

// ---- Recording handler --------------------------------------------------------------

using Message = std::variant<itch::SystemEvent, itch::StockDirectory, itch::TradingAction, itch::AddOrder,
                             itch::OrderExecuted, itch::OrderExecutedWithPrice, itch::OrderCancel,
                             itch::OrderDelete, itch::OrderReplace, itch::Trade, itch::CrossTrade,
                             itch::BrokenTrade, itch::Header>;

struct Recorder {
  std::vector<Message> got;
  template <class T>
  void on(const T& m) { got.emplace_back(m); }
  void on_other(const itch::Header& h) { got.emplace_back(h); }
};

template <class T>
T decode_one(const Bytes& m) {
  Recorder r;
  itch::decode(m.data(), m.size(), r);
  EXPECT_EQ(r.got.size(), 1u);
  return std::get<T>(r.got.at(0));
}

// A short day: every decoded type and two others, in a plausible order.
std::vector<Bytes> sample_day() {
  return {system_event('O', 1),
          stock_directory(1, "AAPL"),
          stock_directory(2, "MSFT"),
          system_event('S', 2),
          trading_action(1, "AAPL", 'T'),
          add_order(1, 10, 'B', 100, "AAPL", 1'500'000),
          add_order_mpid(2, 11, 'S', 200, "MSFT", 1'051'200, "GSCO"),
          other('I'),
          executed(1, 10, 40, 900),
          executed_with_price(2, 11, 50, 901, 'Y', 1'051'100),
          cancel(1, 10, 10),
          replace(2, 11, 12, 120, 1'051'300),
          trade(1, 300, "AAPL", 1'500'100, 902),
          cross(2, 5000, "MSFT", 1'051'000, 903, 'C'),
          broken(1, 902),
          del(1, 10),
          other('Y'),
          system_event('C', 99)};
}

// Decode a framed stream fed in chunks of the given sizes (cycled).
std::vector<Message> parse_in_chunks(const Bytes& stream, const std::vector<std::size_t>& sizes) {
  Recorder r;
  itch::StreamParser p;
  std::size_t i = 0, k = 0;
  while (i < stream.size()) {
    const std::size_t n = std::min(sizes[k++ % sizes.size()], stream.size() - i);
    p.feed(stream.data() + i, n, r);
    i += n;
  }
  p.finish();
  EXPECT_EQ(p.bytes(), stream.size());
  EXPECT_EQ(p.messages(), r.got.size());
  return r.got;
}

// Field-by-field equality of two decoded streams, by type and the fields
// a book uses.
bool same_header(const itch::Header& a, const itch::Header& b) {
  return a.type == b.type && a.locate == b.locate && a.tracking == b.tracking && a.timestamp == b.timestamp;
}
const itch::Header& header_of(const Message& m) {
  return std::visit([](const auto& x) -> const itch::Header& {
    if constexpr (std::is_same_v<std::decay_t<decltype(x)>, itch::Header>) return x; else return x.h;
  }, m);
}

std::filesystem::path temp_path(const std::string& name) {
  return std::filesystem::temp_directory_path() / ("alphaloop_itch_test_" + name);
}

void write_file(const std::filesystem::path& p, const Bytes& b) {
  std::FILE* f = std::fopen(p.string().c_str(), "wb");
  ASSERT_NE(f, nullptr);
  std::fwrite(b.data(), 1, b.size(), f);
  std::fclose(f);
}

Bytes gzip_bytes(const Bytes& data) {
  z_stream z{};
  EXPECT_EQ(deflateInit2(&z, Z_BEST_SPEED, Z_DEFLATED, 16 + MAX_WBITS, 8, Z_DEFAULT_STRATEGY), Z_OK);
  Bytes out(deflateBound(&z, static_cast<uLong>(data.size())) + 64);
  z.next_in = const_cast<Bytes::value_type*>(data.data());
  z.avail_in = static_cast<uInt>(data.size());
  z.next_out = out.data();
  z.avail_out = static_cast<uInt>(out.size());
  EXPECT_EQ(deflate(&z, Z_FINISH), Z_STREAM_END);
  out.resize(out.size() - z.avail_out);
  deflateEnd(&z);
  return out;
}

Bytes read_all(const std::filesystem::path& p, itch::ReadStats* stats = nullptr, std::size_t chunk = 7) {
  Bytes got;
  auto s = itch::read_stream(p.string(), [&](const std::uint8_t* d, std::size_t n) {
    got.insert(got.end(), d, d + n);
  }, chunk);
  if (stats) *stats = s;
  return got;
}

}  // namespace

// ---- Field decoding ----------------------------------------------------------------------

TEST(ItchDecode, BigEndianIntegers) {
  const std::uint8_t b[] = {0x01, 0x02, 0x03, 0x04, 0x05, 0x06, 0x07, 0x08};
  EXPECT_EQ(itch::be16(b), 0x0102u);
  EXPECT_EQ(itch::be32(b), 0x01020304u);
  EXPECT_EQ(itch::be48(b), 0x010203040506ull);
  EXPECT_EQ(itch::be64(b), 0x0102030405060708ull);
}

TEST(ItchDecode, LengthsMatchTheSpecification) {
  // Offsets plus field lengths from the ITCH 5.0 tables.
  const std::pair<char, std::size_t> spec[] = {
      {'S', 12}, {'R', 39}, {'H', 25}, {'Y', 20}, {'L', 26}, {'V', 35}, {'W', 12}, {'K', 28},
      {'J', 35}, {'h', 21}, {'A', 36}, {'F', 40}, {'E', 31}, {'C', 36}, {'X', 23}, {'D', 19},
      {'U', 35}, {'P', 44}, {'Q', 40}, {'B', 19}, {'I', 50}, {'N', 20}, {'O', 48}};
  std::size_t longest = 0;
  for (auto [t, n] : spec) {
    EXPECT_EQ(itch::message_length(t), n) << t;
    longest = std::max(longest, n);
  }
  EXPECT_EQ(itch::kMaxMessageLength, longest);
  for (char t : std::string("aZz0 G")) EXPECT_EQ(itch::message_length(t), 0u) << t;
}

TEST(ItchDecode, HeaderFields) {
  // The largest timestamp: 2^48 - 1 nanoseconds.
  const auto m = Writer{}.header('D', 0xBEEF, 0xFFFFFFFFFFFFull, 0x1234).be(7, 8).b;
  const auto d = decode_one<itch::OrderDelete>(m);
  EXPECT_EQ(d.h.type, 'D');
  EXPECT_EQ(d.h.locate, 0xBEEF);
  EXPECT_EQ(d.h.tracking, 0x1234);
  EXPECT_EQ(d.h.timestamp, 0xFFFFFFFFFFFFull);
  EXPECT_EQ(d.ref, 7u);
}

TEST(ItchDecode, AddOrder) {
  const auto a = decode_one<itch::AddOrder>(add_order(5, 0x0102030405060708ull, 'S', 4'000'000'000u,
                                                      "BRK A", 2'000'000'000u, 34'200'000'000'000ull));
  EXPECT_EQ(a.h.locate, 5);
  EXPECT_EQ(a.h.timestamp, 34'200'000'000'000ull);  // 09:30:00
  EXPECT_EQ(a.ref, 0x0102030405060708ull);
  EXPECT_EQ(a.side, 'S');
  EXPECT_EQ(a.shares, 4'000'000'000u);
  EXPECT_EQ(a.stock.view(), "BRK A");
  EXPECT_EQ(a.price, 2'000'000'000u);  // $200,000.0000, the largest Price(4)
  EXPECT_FALSE(a.attributed);
}

TEST(ItchDecode, AddOrderWithAttribution) {
  const auto a = decode_one<itch::AddOrder>(add_order_mpid(2, 11, 'B', 200, "MSFT", 1'051'200, "GSCO"));
  EXPECT_TRUE(a.attributed);
  EXPECT_EQ(a.ref, 11u);
  EXPECT_EQ(a.side, 'B');
  EXPECT_EQ(a.shares, 200u);
  EXPECT_EQ(a.stock.view(), "MSFT");
  EXPECT_EQ(a.price, 1'051'200u);
}

TEST(ItchDecode, ModifyMessages) {
  const auto e = decode_one<itch::OrderExecuted>(executed(3, 99, 25, 0xA1B2C3D4E5F60718ull));
  EXPECT_EQ(e.ref, 99u);
  EXPECT_EQ(e.shares, 25u);
  EXPECT_EQ(e.match, 0xA1B2C3D4E5F60718ull);

  const auto c = decode_one<itch::OrderExecutedWithPrice>(executed_with_price(3, 99, 5, 77, 'N', 123'456));
  EXPECT_EQ(c.ref, 99u);
  EXPECT_EQ(c.shares, 5u);
  EXPECT_EQ(c.match, 77u);
  EXPECT_FALSE(c.printable);
  EXPECT_EQ(c.price, 123'456u);
  EXPECT_TRUE(decode_one<itch::OrderExecutedWithPrice>(executed_with_price(3, 99, 5, 77, 'Y', 1)).printable);

  const auto x = decode_one<itch::OrderCancel>(cancel(3, 99, 30));
  EXPECT_EQ(x.ref, 99u);
  EXPECT_EQ(x.shares, 30u);

  const auto u = decode_one<itch::OrderReplace>(replace(3, 99, 100, 60, 123'500));
  EXPECT_EQ(u.old_ref, 99u);
  EXPECT_EQ(u.new_ref, 100u);
  EXPECT_EQ(u.shares, 60u);
  EXPECT_EQ(u.price, 123'500u);
}

TEST(ItchDecode, DayMessages) {
  EXPECT_EQ(decode_one<itch::SystemEvent>(system_event('Q', 1)).code, 'Q');
  const auto r = decode_one<itch::StockDirectory>(stock_directory(42, "ZVZZT"));
  EXPECT_EQ(r.h.locate, 42);
  EXPECT_EQ(r.stock.view(), "ZVZZT");
  EXPECT_EQ(r.issue_classification, 'C');
  EXPECT_EQ(r.etp, 'N');
  const auto etf = decode_one<itch::StockDirectory>(stock_directory(43, "QQQ", 'Q', 'Y'));
  EXPECT_EQ(etf.issue_classification, 'Q');
  EXPECT_EQ(etf.etp, 'Y');
  const auto h = decode_one<itch::TradingAction>(trading_action(42, "ZVZZT", 'H'));
  EXPECT_EQ(h.stock.view(), "ZVZZT");
  EXPECT_EQ(h.state, 'H');

  const auto p = decode_one<itch::Trade>(trade(4, 300, "AAPL", 1'500'100, 902));
  EXPECT_EQ(p.shares, 300u);
  EXPECT_EQ(p.stock.view(), "AAPL");
  EXPECT_EQ(p.price, 1'500'100u);
  EXPECT_EQ(p.match, 902u);

  // Cross shares are 8 bytes wide, unlike every other share count.
  const auto q = decode_one<itch::CrossTrade>(cross(4, 0x1'0000'0001ull, "AAPL", 1'499'900, 903, 'O'));
  EXPECT_EQ(q.shares, 0x1'0000'0001ull);
  EXPECT_EQ(q.price, 1'499'900u);
  EXPECT_EQ(q.match, 903u);
  EXPECT_EQ(q.cross_type, 'O');

  EXPECT_EQ(decode_one<itch::BrokenTrade>(broken(4, 902)).match, 902u);
}

TEST(ItchDecode, OtherKnownTypesPassAHeader) {
  for (char t : std::string("YLVWKJhINO")) {
    const auto h = decode_one<itch::Header>(other(t));
    EXPECT_EQ(h.type, t);
    EXPECT_EQ(h.locate, 1);
    EXPECT_EQ(h.timestamp, 13u);
  }
}

TEST(ItchDecode, SymbolKeepsInnerSpaces) {
  EXPECT_EQ(decode_one<itch::StockDirectory>(stock_directory(1, "BRK A")).stock.view(), "BRK A");
  EXPECT_EQ(decode_one<itch::StockDirectory>(stock_directory(1, "ABCDEFGH")).stock.view(), "ABCDEFGH");
  EXPECT_EQ(decode_one<itch::StockDirectory>(stock_directory(1, "")).stock.view(), "");
}

TEST(ItchDecode, RejectsUnknownTypes) {
  Recorder r;
  for (char t : std::string("aZ0")) {
    Bytes m = add_order(1, 1, 'B', 1, "A", 1);
    m[0] = static_cast<std::uint8_t>(t);
    EXPECT_THROW(itch::decode(m.data(), m.size(), r), itch::ParseError) << t;
  }
  const Bytes zero = {0x00};
  EXPECT_THROW(itch::decode(zero.data(), zero.size(), r), itch::ParseError);
  EXPECT_THROW(itch::decode(zero.data(), 0, r), itch::ParseError);
  EXPECT_TRUE(r.got.empty());
}

TEST(ItchDecode, RejectsWrongLengths) {
  Recorder r;
  for (const Bytes& good : sample_day()) {
    Bytes longer = good;
    longer.push_back(0);
    EXPECT_THROW(itch::decode(longer.data(), longer.size(), r), itch::ParseError) << char(good[0]);
    EXPECT_THROW(itch::decode(good.data(), good.size() - 1, r), itch::ParseError) << char(good[0]);
  }
  EXPECT_TRUE(r.got.empty());
}

// ---- Framing ---------------------------------------------------------------------------------

TEST(ItchStream, DecodesADayInOrder) {
  const auto day = sample_day();
  const auto got = parse_in_chunks(frame(day), {1 << 20});
  ASSERT_EQ(got.size(), day.size());
  for (std::size_t i = 0; i < day.size(); ++i) EXPECT_EQ(header_of(got[i]).type, char(day[i][0])) << i;
  const auto& u = std::get<itch::OrderReplace>(got[11]);
  EXPECT_EQ(u.old_ref, 11u);
  EXPECT_EQ(u.new_ref, 12u);
}

TEST(ItchStream, ResultDoesNotDependOnChunking) {
  const auto stream = frame(sample_day());
  const auto whole = parse_in_chunks(stream, {stream.size()});
  // One byte at a time splits every length prefix and every message.
  for (const std::vector<std::size_t>& sizes :
       std::vector<std::vector<std::size_t>>{{1}, {2}, {3}, {13}, {1, 2, 39, 5}, {40, 1}}) {
    const auto got = parse_in_chunks(stream, sizes);
    ASSERT_EQ(got.size(), whole.size());
    for (std::size_t i = 0; i < got.size(); ++i) EXPECT_TRUE(same_header(header_of(got[i]), header_of(whole[i])));
  }
  std::mt19937 rng(17);
  std::uniform_int_distribution<std::size_t> size(1, 64);
  for (int trial = 0; trial < 200; ++trial) {
    std::vector<std::size_t> sizes(9);
    for (auto& s : sizes) s = size(rng);
    const auto got = parse_in_chunks(stream, sizes);
    ASSERT_EQ(got.size(), whole.size());
    for (std::size_t i = 0; i < got.size(); ++i) {
      ASSERT_TRUE(same_header(header_of(got[i]), header_of(whole[i])));
      if (auto* a = std::get_if<itch::AddOrder>(&got[i])) {
        const auto& b = std::get<itch::AddOrder>(whole[i]);
        ASSERT_EQ(a->ref, b.ref);
        ASSERT_EQ(a->shares, b.shares);
        ASSERT_EQ(a->price, b.price);
      }
    }
  }
}

TEST(ItchStream, EmptyStreamIsEmpty) {
  Recorder r;
  itch::StreamParser p;
  p.feed(nullptr, 0, r);
  EXPECT_NO_THROW(p.finish());
  EXPECT_EQ(p.messages(), 0u);
}

TEST(ItchStream, TruncatedStreamFailsAtFinish) {
  const auto stream = frame(sample_day());
  // Cutting anywhere but at a message boundary leaves part of a frame.
  std::vector<std::size_t> boundaries{0};
  for (const auto& m : sample_day()) boundaries.push_back(boundaries.back() + 2 + m.size());
  for (std::size_t cut = 1; cut < stream.size(); ++cut) {
    Recorder r;
    itch::StreamParser p;
    p.feed(stream.data(), cut, r);
    const bool at_boundary = std::find(boundaries.begin(), boundaries.end(), cut) != boundaries.end();
    if (at_boundary) {
      EXPECT_NO_THROW(p.finish()) << cut;
    } else {
      EXPECT_THROW(p.finish(), itch::ParseError) << cut;
    }
  }
}

TEST(ItchStream, RejectsImpossibleFrameLengths) {
  for (std::uint16_t len : {std::uint16_t{0}, std::uint16_t{51}, std::uint16_t{0xFFFF}}) {
    Bytes stream = frame({system_event('O', 1)});
    stream.push_back(static_cast<std::uint8_t>(len >> 8));
    stream.push_back(static_cast<std::uint8_t>(len));
    stream.resize(stream.size() + 60, 0);
    for (std::size_t chunk : {std::size_t{1}, stream.size()}) {
      EXPECT_THROW(parse_in_chunks(stream, {chunk}), itch::ParseError) << len << " " << chunk;
    }
  }
}

TEST(ItchStream, ErrorNamesTheMessageAndByte) {
  auto day = sample_day();
  day[3][0] = 'z';  // the fourth message: unknown type
  const auto stream = frame(day);
  Recorder r;
  itch::StreamParser p;
  try {
    p.feed(stream.data(), stream.size(), r);
    FAIL() << "expected ParseError";
  } catch (const itch::ParseError& e) {
    const std::string what = e.what();
    EXPECT_NE(what.find("unknown message type 'z'"), std::string::npos) << what;
    EXPECT_NE(what.find("message 4,"), std::string::npos) << what;
    const std::size_t byte = 3 * 2 + day[0].size() + day[1].size() + day[2].size();
    EXPECT_NE(what.find("byte " + std::to_string(byte)), std::string::npos) << what;
  }
  EXPECT_EQ(r.got.size(), 3u);  // the messages before it were delivered
}

// ---- Reading files ------------------------------------------------------------------------

TEST(ItchFile, ReadsPlainFiles) {
  const auto data = frame(sample_day());
  const auto path = temp_path("plain.bin");
  write_file(path, data);
  itch::ReadStats s;
  EXPECT_EQ(read_all(path, &s), data);
  EXPECT_FALSE(s.gzip);
  EXPECT_EQ(s.file_bytes, data.size());
  EXPECT_EQ(s.stream_bytes, data.size());
  std::filesystem::remove(path);
}

TEST(ItchFile, ReadsGzipFilesInAnyChunkSize) {
  Bytes data;
  for (int i = 0; i < 300; ++i) {  // large enough to need several inflate calls
    const auto day = frame(sample_day());
    data.insert(data.end(), day.begin(), day.end());
  }
  const auto gz = gzip_bytes(data);
  const auto path = temp_path("day.gz");
  write_file(path, gz);
  for (std::size_t chunk : {std::size_t{1}, std::size_t{7}, std::size_t{4096}, std::size_t{1} << 20}) {
    itch::ReadStats s;
    EXPECT_EQ(read_all(path, &s, chunk), data) << chunk;
    EXPECT_TRUE(s.gzip);
    EXPECT_EQ(s.file_bytes, gz.size());
    EXPECT_EQ(s.stream_bytes, data.size());
  }
  std::filesystem::remove(path);
}

TEST(ItchFile, ReadsConcatenatedGzipMembers) {
  const auto a = frame({system_event('O', 1), stock_directory(1, "AAPL")});
  const auto b = frame({add_order(1, 10, 'B', 100, "AAPL", 1'500'000), system_event('C', 9)});
  Bytes gz = gzip_bytes(a);
  const auto gz_b = gzip_bytes(b);
  gz.insert(gz.end(), gz_b.begin(), gz_b.end());
  const auto path = temp_path("members.gz");
  write_file(path, gz);
  Bytes both = a;
  both.insert(both.end(), b.begin(), b.end());
  EXPECT_EQ(read_all(path), both);
  std::filesystem::remove(path);
}

TEST(ItchFile, RejectsTruncatedAndCorruptGzip) {
  const auto gz = gzip_bytes(frame(sample_day()));
  const auto path = temp_path("bad.gz");

  write_file(path, Bytes(gz.begin(), gz.end() - 6));  // cut inside the trailer
  EXPECT_THROW(read_all(path), std::runtime_error);

  Bytes corrupt = gz;
  corrupt[corrupt.size() - 6] ^= 0xFF;  // flip a byte of the CRC-32
  write_file(path, corrupt);
  EXPECT_THROW(read_all(path), std::runtime_error);

  EXPECT_THROW(read_all(temp_path("does_not_exist.gz")), std::runtime_error);
  std::filesystem::remove(path);
}

TEST(ItchFile, ParsesAGzipDayEndToEnd) {
  const auto path = temp_path("e2e.gz");
  write_file(path, gzip_bytes(frame(sample_day())));
  Recorder r;
  itch::StreamParser p;
  itch::read_stream(path.string(), [&](const std::uint8_t* d, std::size_t n) { p.feed(d, n, r); }, 5);
  p.finish();
  EXPECT_EQ(r.got.size(), sample_day().size());
  EXPECT_EQ(std::get<itch::SystemEvent>(r.got.back()).code, 'C');
  std::filesystem::remove(path);
}

// ---- Price levels -------------------------------------------------------------

TEST(ItchLevels, SubPennyAndCentGrids) {
  EXPECT_EQ(itch::level_index(0), 0);
  EXPECT_EQ(itch::level_index(1), 1);            // $0.0001
  EXPECT_EQ(itch::level_index(9'999), 9'999);    // $0.9999
  EXPECT_EQ(itch::level_index(10'000), 10'000);  // $1.00
  EXPECT_EQ(itch::level_index(10'100), 10'001);  // $1.01
  EXPECT_EQ(itch::level_index(1'999'999'900), 10'000 + (1'999'999'900 - 10'000) / 100);  // $199,999.99
}

TEST(ItchLevels, RoundTripsAndKeepsOrder) {
  std::mt19937_64 rng(7);
  std::uniform_int_distribution<std::uint32_t> below(0, 9'999);
  std::uniform_int_distribution<std::uint32_t> cents(0, 19'999'899);
  std::vector<std::uint32_t> prices;
  for (int i = 0; i < 20'000; ++i) {
    prices.push_back(i % 2 ? below(rng) : 10'000 + 100 * cents(rng));
  }
  std::sort(prices.begin(), prices.end());
  std::int64_t last = -1;
  std::uint32_t last_price = 0;
  for (std::uint32_t p : prices) {
    const std::int64_t level = itch::level_index(p);
    EXPECT_EQ(itch::level_price(level), p);
    if (last >= 0) EXPECT_EQ(level > last, p > last_price) << p;
    EXPECT_GE(level, last);
    last = level;
    last_price = p;
  }
}

TEST(ItchLevels, RejectsPricesOffTheTickGrid) {
  EXPECT_THROW(itch::level_index(10'001), itch::ParseError);   // $1.0001
  EXPECT_THROW(itch::level_index(123'456), itch::ParseError);  // $12.3456
  EXPECT_THROW(itch::level_price(-1), itch::ParseError);
  EXPECT_THROW(itch::level_price(std::int64_t{1} << 40), itch::ParseError);
}
