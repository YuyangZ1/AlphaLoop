import test from "node:test";
import assert from "node:assert/strict";
import { pct, num, date } from "../assets/js/lib/format.js";

test("pct formats fractions as percentages", () => {
  assert.equal(pct(0.342737), "34.3%");
  assert.equal(pct(-0.085713), "−8.6%");
  assert.equal(pct(0.148, 1, true), "+14.8%");
  assert.equal(pct(-0.025, 1), "−2.5%");
  assert.equal(pct(0, 0, true), "0%");
  assert.equal(pct(-0.00001, 1), "0.0%"); // no "−0.0%"
  assert.equal(pct(null), "—");
});

test("num uses a true minus sign", () => {
  assert.equal(num(1.823655), "1.82");
  assert.equal(num(-1.5, 1), "−1.5");
});

test("date styles", () => {
  assert.equal(date("2026-01-30"), "Jan 30, 2026");
  assert.equal(date("2026-01-30", "short"), "Jan 30");
  assert.equal(date("2025-12-31", "month"), "Dec ’25");
});
