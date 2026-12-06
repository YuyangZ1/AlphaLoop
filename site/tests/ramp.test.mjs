import { test } from "node:test";
import assert from "node:assert/strict";
import { RAMP, rampColor, extent, rank } from "../assets/js/lib/ramp.js";

test("ramp ends are the first and last steps, and t is clamped", () => {
  assert.equal(rampColor(0), RAMP[0]);
  assert.equal(rampColor(1), RAMP.at(-1));
  assert.equal(rampColor(-3), RAMP[0]);
  assert.equal(rampColor(7), RAMP.at(-1));
  assert.equal(rampColor(NaN), RAMP[0]);
});

test("ramp hits every step exactly and interpolates between them", () => {
  RAMP.forEach((c, i) => assert.equal(rampColor(i / (RAMP.length - 1)), c));
  // Halfway between #0e3d7e and #0f4a96.
  assert.equal(rampColor(0.5 / (RAMP.length - 1)), "#0f448a");
});

test("ramp gets lighter as t grows", () => {
  const lum = (h) => [1, 3, 5].reduce((s, i) => s + parseInt(h.slice(i, i + 2), 16), 0);
  for (let t = 0; t < 1; t += 0.05) assert.ok(lum(rampColor(t + 0.05)) >= lum(rampColor(t)));
});

test("extent and rank skip missing cells", () => {
  const grid = [[1.5, null], [2.5, 0.5], [NaN, 2.5]];
  assert.deepEqual(extent(grid), [0.5, 2.5]);
  assert.equal(extent([[null]]), null);
  assert.deepEqual(rank(grid, 1.5), { rank: 3, of: 4 });
  assert.deepEqual(rank(grid, 2.5), { rank: 1, of: 4 });
});
