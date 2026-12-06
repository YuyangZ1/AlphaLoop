// Sequential colour for heatmaps: one blue hue, the reference palette's
// steps 700 to 100. On the dark surface the lowest values are darkest and
// recede toward it; the highest are lightest.

export const RAMP = [
  "#0e3d7e", "#0f4a96", "#1757ac", "#1b64be", "#2370cd", "#257de0", "#338ced",
  "#519ced", "#6aabf1", "#84b9f3", "#9dc8f7", "#b6d5f8", "#cce3fd",
];

const rgb = (hex) => [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16));
const hex = (c) => `#${c.map((v) => Math.round(v).toString(16).padStart(2, "0")).join("")}`;

// Colour at t in [0, 1] (clamped), interpolated between neighbouring steps.
export function rampColor(t) {
  const x = Math.min(1, Math.max(0, Number.isFinite(t) ? t : 0)) * (RAMP.length - 1);
  const i = Math.min(RAMP.length - 2, Math.floor(x));
  const f = x - i;
  const a = rgb(RAMP[i]);
  const b = rgb(RAMP[i + 1]);
  return hex(a.map((v, k) => v + (b[k] - v) * f));
}

// [min, max] of the finite values in a 2-D array; null when there are none.
export function extent(grid) {
  const vals = grid.flat().filter((v) => v != null && Number.isFinite(v));
  return vals.length ? [Math.min(...vals), Math.max(...vals)] : null;
}

// Rank of `value` among the finite values (1 = highest) and their count.
export function rank(grid, value) {
  const vals = grid.flat().filter((v) => v != null && Number.isFinite(v));
  return { rank: 1 + vals.filter((v) => v > value).length, of: vals.length };
}
