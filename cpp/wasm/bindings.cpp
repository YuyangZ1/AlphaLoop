// JavaScript bindings for the browser demo (Emscripten embind).
//
// Built by scripts/build_wasm.sh into site/assets/wasm/. The engine sources
// are compiled unchanged; this file only converts between C++ structs and
// plain JavaScript objects. Prices cross the boundary as integer ticks
// (1 tick = $0.01) and all values fit in a double exactly.

#include <emscripten/bind.h>
#include <emscripten/val.h>

#include <cstdint>
#include <vector>

#include "book_session.hpp"
#include "speed_test.hpp"

using emscripten::val;
using namespace alphaloop;
using namespace alphaloop::demo;

namespace {

double d(std::uint64_t v) { return static_cast<double>(v); }
double d(std::int64_t v) { return static_cast<double>(v); }
const char* side_name(Side s) { return s == Side::Buy ? "buy" : "sell"; }

val trade_to_js(const Trade& t, Side aggressor) {
  val o = val::object();
  o.set("maker", d(t.maker_id));
  o.set("taker", d(t.taker_id));
  o.set("price", d(t.price));
  o.set("qty", d(t.quantity));
  o.set("aggressor", side_name(aggressor));
  return o;
}

val price_or_null(const std::optional<Price>& p) { return p ? val(d(*p)) : val::null(); }

// One visitor's book. Exposed to JavaScript as `Session`.
class Session {
 public:
  explicit Session(double seed) : s_(static_cast<std::uint64_t>(seed)) {}

  void seed(int orders) { s_.seed_book(static_cast<std::size_t>(orders)); }

  val submit(const std::string& side, const std::string& type, double price, double qty) {
    val out = val::object();
    if (side != "buy" && side != "sell") return error(out, "side must be buy or sell");
    if (type != "limit" && type != "market") return error(out, "type must be limit or market");
    if (!(qty >= 1 && qty <= d(BookSession::kMaxQuantity)) || qty != static_cast<double>(static_cast<std::uint64_t>(qty)))
      return error(out, "quantity must be a whole number between 1 and 1,000,000");
    const bool limit = type == "limit";
    if (limit && !(price >= d(BookSession::kMinPrice) && price <= d(BookSession::kMaxPrice) &&
                   price == static_cast<double>(static_cast<std::int64_t>(price))))
      return error(out, "price must be between 0.01 and 10,000.00");
    const SubmitResult r = s_.submit(side == "buy" ? Side::Buy : Side::Sell,
                                     limit ? OrderType::Limit : OrderType::Market,
                                     limit ? static_cast<Price>(price) : 0,
                                     static_cast<Quantity>(qty));
    if (!r.ok) return error(out, r.error);
    out.set("ok", true);
    out.set("id", d(r.id));
    val trades = val::array();
    for (const Trade& t : r.trades) trades.call<void>("push", trade_to_js(t, side == "buy" ? Side::Buy : Side::Sell));
    out.set("trades", trades);
    out.set("filled", d(r.filled));
    out.set("rested", d(r.rested));
    return out;
  }

  bool cancel(double id) { return id >= 1 && s_.cancel(static_cast<OrderId>(id)); }

  val flow(int ops) {
    const FlowResult r = s_.random_flow(static_cast<std::size_t>(ops));
    val out = val::object();
    out.set("submitted", d(std::uint64_t{r.submitted}));
    out.set("cancelled", d(std::uint64_t{r.cancelled}));
    val trades = val::array();
    for (const TapeTrade& t : r.trades) trades.call<void>("push", trade_to_js(t.trade, t.aggressor));
    out.set("trades", trades);
    return out;
  }

  val snapshot(int levels) const {
    val out = val::object();
    const OrderBook& b = s_.book();
    out.set("bestBid", price_or_null(b.best_bid()));
    out.set("bestAsk", price_or_null(b.best_ask()));
    out.set("orders", d(std::uint64_t{b.order_count()}));
    out.set("bids", levels_to_js(s_.depth(Side::Buy, static_cast<std::size_t>(levels))));
    out.set("asks", levels_to_js(s_.depth(Side::Sell, static_cast<std::size_t>(levels))));
    return out;
  }

  // The resting order with this id, or null once it has filled or been cancelled.
  val order(double id) const {
    const auto r = s_.find(static_cast<OrderId>(id));
    if (!r) return val::null();
    val o = val::object();
    o.set("id", d(r->id));
    o.set("side", side_name(r->side));
    o.set("price", d(r->price));
    o.set("remaining", d(r->remaining));
    return o;
  }

  bool consistent() const { return s_.consistent(); }

 private:
  static val error(val& out, const std::string& msg) {
    out.set("ok", false);
    out.set("error", msg);
    return out;
  }

  static val levels_to_js(const std::vector<LevelView>& levels) {
    val arr = val::array();
    for (const LevelView& l : levels) {
      val o = val::object();
      o.set("price", d(l.price));
      o.set("qty", d(l.quantity));
      o.set("orders", d(std::uint64_t{l.orders}));
      arr.call<void>("push", o);
    }
    return arr;
  }

  BookSession s_;
};

val run_speed_test(int ops, double seed) {
  const SpeedResult r = speed_test(static_cast<std::size_t>(ops), static_cast<std::uint64_t>(seed));
  auto run = [](const SpeedRun& s) {
    val o = val::object();
    o.set("seconds", s.seconds);
    o.set("mops", s.mops);
    o.set("checksum", d(s.checksum));
    return o;
  };
  val out = val::object();
  out.set("ops", d(std::uint64_t{r.ops}));
  out.set("depthMean", r.depth_mean);
  out.set("baseline", run(r.baseline));
  out.set("optimized", run(r.optimized));
  return out;
}

}  // namespace

EMSCRIPTEN_BINDINGS(alphaloop) {
  emscripten::class_<Session>("Session")
      .constructor<double>()
      .function("seed", &Session::seed)
      .function("submit", &Session::submit)
      .function("cancel", &Session::cancel)
      .function("flow", &Session::flow)
      .function("snapshot", &Session::snapshot)
      .function("order", &Session::order)
      .function("consistent", &Session::consistent);
  emscripten::function("speedTest", &run_speed_test);
  emscripten::constant("MIN_PRICE", d(BookSession::kMinPrice));
  emscripten::constant("MAX_PRICE", d(BookSession::kMaxPrice));
  emscripten::constant("START_MID", d(BookSession::kStartMid));
}
