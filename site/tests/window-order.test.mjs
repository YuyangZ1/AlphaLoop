// Order of the backtest windows in the strategy and attribution sections.
import { test } from "node:test";
import assert from "node:assert/strict";
import { windowOrder } from "../assets/js/lib/ui.js";

test("out-of-sample first, then the second window, then in-sample", () => {
  const ids = (xs) => windowOrder(xs).map((x) => x.id);
  assert.deepEqual(ids([{ id: "is" }, { id: "oos" }]), ["oos", "is"]);
  assert.deepEqual(ids([{ id: "is" }, { id: "oos" }, { id: "oos2" }]), ["oos", "oos2", "is"]);
  assert.deepEqual(ids([{ id: "oos2" }, { id: "is" }, { id: "oos" }]), ["oos", "oos2", "is"]);
});

test("does not reorder its input", () => {
  const xs = [{ id: "is" }, { id: "oos" }];
  windowOrder(xs);
  assert.deepEqual(xs.map((x) => x.id), ["is", "oos"]);
});
