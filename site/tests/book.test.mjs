import test from "node:test";
import assert from "node:assert/strict";
import { ticksToPrice, parsePrice, parseQty, barFractions, spread, pushTrades } from "../assets/js/lib/book.js";
import { int } from "../assets/js/lib/format.js";

test("ticks format as dollars and cents", () => {
  assert.equal(ticksToPrice(10001), "100.01");
  assert.equal(ticksToPrice(1), "0.01");
  assert.equal(ticksToPrice(1000000), "10000.00");
});

test("parsePrice accepts at most two decimals and rejects anything else", () => {
  assert.equal(parsePrice("100"), 10000);
  assert.equal(parsePrice("100.5"), 10050);
  assert.equal(parsePrice(" 100.05 "), 10005);
  assert.equal(parsePrice("0.01"), 1);
  for (const bad of ["", "0", "0.00", "1.234", "-1", "1e3", "abc", "100.", ".5", "1,000"]) {
    assert.equal(parsePrice(bad), null, bad);
  }
});

test("parsePrice round-trips with ticksToPrice", () => {
  for (const t of [1, 99, 100, 9999, 10001, 123456]) assert.equal(parsePrice(ticksToPrice(t)), t);
});

test("parseQty accepts positive whole numbers only", () => {
  assert.equal(parseQty("250"), 250);
  for (const bad of ["", "0", "1.5", "-3", "1e2", "ten"]) assert.equal(parseQty(bad), null, bad);
});

test("bar fractions share one scale across both sides", () => {
  const f = barFractions([{ qty: 50 }, { qty: 100 }], [{ qty: 200 }]);
  assert.deepEqual(f, { bids: [0.25, 0.5], asks: [1] });
  assert.deepEqual(barFractions([], []), { bids: [], asks: [] });
});

test("spread needs both sides", () => {
  assert.equal(spread({ bestBid: 9999, bestAsk: 10001 }), 2);
  assert.equal(spread({ bestBid: null, bestAsk: 10001 }), null);
});

test("pushTrades puts the newest trade first and caps the tape", () => {
  const tape = pushTrades([{ id: "old" }], [{ id: "a" }, { id: "b" }], 3);
  assert.deepEqual(tape.map((t) => t.id), ["b", "a", "old"]);
  assert.equal(pushTrades(tape, [{ id: "c" }], 2).length, 2);
});

test("int adds thousands separators", () => {
  assert.equal(int(200000), "200,000");
  assert.equal(int(2550148), "2,550,148");
  assert.equal(int(7), "7");
  assert.equal(int(null), "—");
});
