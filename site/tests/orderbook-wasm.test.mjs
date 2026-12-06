// Tests the compiled WebAssembly module through its JavaScript interface.
// The matching logic itself is tested natively (cpp/tests/); these tests
// check the boundary: argument checks, conversions, and that the shipped
// build behaves like the native one. Needs scripts/build_wasm.sh first.

import test from "node:test";
import assert from "node:assert/strict";
import { existsSync } from "node:fs";

const url = new URL("../assets/wasm/orderbook.mjs", import.meta.url);
if (!existsSync(url)) throw new Error("site/assets/wasm/orderbook.mjs is missing: run scripts/build_wasm.sh");
const { default: createOrderBook } = await import(url);
const wasm = await createOrderBook();

function fresh() {
  return new wasm.Session(7);
}

test("a seeded book opens with both sides and no cross", () => {
  const s = fresh();
  s.seed(60);
  const snap = s.snapshot(8);
  assert.equal(snap.orders, 60);
  assert.ok(snap.bestBid < snap.bestAsk);
  assert.equal(snap.bids[0].price, snap.bestBid);
  assert.equal(snap.asks[0].price, snap.bestAsk);
  assert.ok(snap.bids.length <= 8 && snap.asks.length <= 8);
  for (let i = 1; i < snap.bids.length; i++) assert.ok(snap.bids[i].price < snap.bids[i - 1].price);
  for (let i = 1; i < snap.asks.length; i++) assert.ok(snap.asks[i].price > snap.asks[i - 1].price);
  assert.ok(s.consistent());
  s.delete();
});

test("the same seed gives every visitor the same opening book", () => {
  const a = fresh(), b = fresh();
  a.seed(60); b.seed(60);
  assert.deepEqual(a.snapshot(20), b.snapshot(20));
  a.delete(); b.delete();
});

test("a crossing limit order trades at the maker's price and rests the rest", () => {
  const s = fresh();
  const maker = s.submit("sell", "limit", 10001, 40);
  const taker = s.submit("buy", "limit", 10002, 100);
  assert.equal(taker.ok, true);
  assert.deepEqual(taker.trades, [{ maker: maker.id, taker: taker.id, price: 10001, qty: 40, aggressor: "buy" }]);
  assert.equal(taker.filled, 40);
  assert.equal(taker.rested, 60);
  assert.equal(s.order(maker.id), null);
  assert.deepEqual(s.order(taker.id), { id: taker.id, side: "buy", price: 10002, remaining: 60 });
  s.delete();
});

test("a market order never rests", () => {
  const s = fresh();
  s.submit("buy", "limit", 9999, 10);
  const m = s.submit("sell", "market", 0, 25);
  assert.equal(m.filled, 10);
  assert.equal(m.rested, 0);
  assert.equal(m.trades[0].aggressor, "sell");
  assert.equal(s.order(m.id), null);
  assert.equal(s.snapshot(5).orders, 0);
  s.delete();
});

test("cancel removes a resting order once", () => {
  const s = fresh();
  const o = s.submit("buy", "limit", 9990, 30);
  assert.equal(s.cancel(o.id), true);
  assert.equal(s.cancel(o.id), false);
  assert.equal(s.cancel(-1), false);
  assert.equal(s.snapshot(5).bids.length, 0);
  s.delete();
});

test("invalid input is rejected at the boundary", () => {
  const s = fresh();
  const bad = [
    ["hold", "limit", 10000, 10],
    ["buy", "stop", 10000, 10],
    ["buy", "limit", 10000, 0],
    ["buy", "limit", 10000, 1.5],
    ["buy", "limit", 10000, NaN],
    ["buy", "limit", 10000, 1_000_001],
    ["buy", "limit", 0, 10],
    ["buy", "limit", 100.5, 10],
    ["buy", "limit", NaN, 10],
    ["sell", "limit", 1_000_001, 10],
  ];
  for (const args of bad) {
    const r = s.submit(...args);
    assert.equal(r.ok, false, JSON.stringify(args));
    assert.equal(typeof r.error, "string");
  }
  assert.equal(s.snapshot(5).orders, 0);
  assert.equal(s.submit("buy", "limit", 1, 1).id, 1); // rejected orders use no ids
  assert.equal(s.submit("buy", "market", NaN, 5).ok, true); // a market order ignores price
  s.delete();
});

test("simulated flow keeps the session consistent with the engine", () => {
  const s = fresh();
  s.seed(60);
  let trades = 0;
  for (let i = 0; i < 200; i++) {
    const r = s.flow(25);
    trades += r.trades.length;
    for (const t of r.trades) assert.ok(t.aggressor === "buy" || t.aggressor === "sell");
    assert.ok(s.consistent(), `after batch ${i}`);
  }
  assert.ok(trades > 100);
  s.delete();
});

test("the speed test runs both books on the same flow and they agree", () => {
  const r = wasm.speedTest(20000, 42);
  assert.equal(r.ops, 20000);
  assert.ok(r.baseline.checksum > 0);
  assert.equal(r.baseline.checksum, r.optimized.checksum);
});

test("the speed test checksum matches the native build", () => {
  // The native Apple Clang build of the same flow (engine_bench's workload,
  // seed 42, 50,000 timed ops) gives 640,169; recorded in docs/cpp/TESTING.md. Emscripten
  // and Apple Clang share libc++, so the generated flow is identical. GCC's
  // libstdc++ implements the std:: distributions differently and generates a
  // different flow, so this value is not checked in the native GCC job.
  assert.equal(wasm.speedTest(50000, 42).optimized.checksum, 640169);
});
