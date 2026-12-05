// Scales and tick generation for the SVG charts. Pure functions, no DOM:
// covered by site/tests/scale.test.mjs.

export function linearScale([d0, d1], [r0, r1]) {
  const span = d1 - d0 || 1;
  const f = (v) => r0 + ((v - d0) / span) * (r1 - r0);
  f.invert = (px) => d0 + ((px - r0) / (r1 - r0)) * span;
  f.domain = [d0, d1];
  f.range = [r0, r1];
  return f;
}

// "Nice" step for roughly `count` intervals: 1, 2, 2.5 or 5 times a power of ten.
export function niceStep(span, count) {
  if (!(span > 0) || !(count > 0)) return 1;
  const raw = span / count;
  const power = 10 ** Math.floor(Math.log10(raw));
  const m = raw / power;
  const nice = m <= 1 ? 1 : m <= 2 ? 2 : m <= 2.5 ? 2.5 : m <= 5 ? 5 : 10;
  return nice * power;
}

// Domain expanded outward to whole steps, and the ticks inside it.
export function niceDomain(min, max, count = 5) {
  if (min === max) {
    const pad = Math.abs(min) * 0.1 || 1;
    min -= pad;
    max += pad;
  }
  const step = niceStep(max - min, count);
  const lo = roundTo(Math.floor(min / step + 1e-9) * step, step);
  const hi = roundTo(Math.ceil(max / step - 1e-9) * step, step);
  const ticks = [];
  for (let v = lo; v <= hi + step / 2; v += step) ticks.push(roundTo(v, step));
  return { domain: [lo, hi], ticks, step };
}

function roundTo(v, step) {
  const decimals = Math.max(0, -Math.floor(Math.log10(step)) + 2);
  const r = Number(v.toFixed(decimals));
  return Object.is(r, -0) ? 0 : r;
}

// Indices of the first trading day of each month, thinned to at most `max`.
export function monthTicks(dates, max = 7) {
  const idx = [];
  for (let i = 0; i < dates.length; i++) {
    if (i === 0 || dates[i].slice(0, 7) !== dates[i - 1].slice(0, 7)) idx.push(i);
  }
  const every = Math.ceil(idx.length / max);
  return idx.filter((_, k) => k % every === 0);
}

// Index of the point nearest to x in an ascending array of x positions.
export function nearestIndex(xs, x) {
  let lo = 0;
  let hi = xs.length - 1;
  while (hi - lo > 1) {
    const mid = (lo + hi) >> 1;
    if (xs[mid] <= x) lo = mid;
    else hi = mid;
  }
  return Math.abs(xs[hi] - x) < Math.abs(xs[lo] - x) ? hi : lo;
}
