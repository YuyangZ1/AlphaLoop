// Run: node --test site/tests/
import test from "node:test";
import assert from "node:assert/strict";
import { linearScale, niceStep, niceDomain, monthTicks, nearestIndex } from "../assets/js/lib/scale.js";

test("linearScale maps and inverts", () => {
  const s = linearScale([0, 10], [100, 200]);
  assert.equal(s(0), 100);
  assert.equal(s(5), 150);
  assert.equal(s.invert(175), 7.5);
  const flipped = linearScale([-1, 1], [300, 0]); // y axis: larger values higher up
  assert.equal(flipped(1), 0);
  assert.equal(flipped(-1), 300);
});

test("niceStep picks 1, 2, 2.5 or 5 times a power of ten", () => {
  assert.equal(niceStep(10, 5), 2);
  assert.equal(niceStep(0.1, 4), 0.025);
  assert.equal(niceStep(0.3, 4), 0.1);
  assert.equal(niceStep(700, 4), 200);
  assert.equal(niceStep(900, 4), 250);
});

test("niceDomain covers the data with whole steps", () => {
  const { domain, ticks, step } = niceDomain(-0.0857, 0, 4);
  assert.equal(step, 0.025);
  assert.deepEqual(domain, [-0.1, 0]);
  assert.deepEqual(ticks, [-0.1, -0.075, -0.05, -0.025, 0]);
  for (const [lo, hi] of [[-0.023, 0.187], [0.9, 1.2], [3, 47.4]]) {
    const d = niceDomain(lo, hi, 4);
    assert.ok(d.domain[0] <= lo && d.domain[1] >= hi, `${lo}..${hi} inside ${d.domain}`);
    assert.equal(d.ticks[0], d.domain[0]);
    assert.equal(d.ticks.at(-1), d.domain[1]);
  }
});

test("niceDomain handles a flat series", () => {
  const { domain } = niceDomain(0, 0);
  assert.ok(domain[0] < 0 && domain[1] > 0);
});

test("ticks carry no floating-point noise or negative zero", () => {
  const { ticks } = niceDomain(-0.3, 0.3, 6);
  for (const t of ticks) {
    assert.ok(!Object.is(t, -0));
    assert.ok(String(t).length < 8, `tick ${t}`);
  }
});

test("monthTicks marks the first trading day of each month", () => {
  const dates = ["2025-12-31", "2026-01-02", "2026-01-05", "2026-02-02", "2026-02-03", "2026-03-02"];
  assert.deepEqual(monthTicks(dates, 10), [0, 1, 3, 5]);
  assert.deepEqual(monthTicks(dates, 2), [0, 3]);
});

test("nearestIndex snaps to the closest x", () => {
  const xs = [0, 10, 20, 30];
  assert.equal(nearestIndex(xs, -5), 0);
  assert.equal(nearestIndex(xs, 14), 1);
  assert.equal(nearestIndex(xs, 16), 2);
  assert.equal(nearestIndex(xs, 99), 3);
});
