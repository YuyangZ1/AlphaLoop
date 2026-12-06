// Helpers for the live order book section. Prices travel as integer ticks
// (1 tick = $0.01), the same as in the C++ engine, and are converted only for
// display and input.

export const TICK = 0.01;

export function ticksToPrice(ticks) {
  return (ticks / 100).toFixed(2);
}

// Parse a price typed by the visitor ("100", "100.5", "100.05") into ticks.
// Returns null for anything that is not a positive price with at most two
// decimals, so a typo is rejected instead of rounded.
export function parsePrice(text) {
  const s = String(text).trim();
  if (!/^\d+(\.\d{1,2})?$/.test(s)) return null;
  const [whole, frac = ""] = s.split(".");
  const ticks = Number(whole) * 100 + Number(frac.padEnd(2, "0"));
  return ticks > 0 && Number.isSafeInteger(ticks) ? ticks : null;
}

export function parseQty(text) {
  const s = String(text).trim();
  if (!/^\d+$/.test(s)) return null;
  const q = Number(s);
  return q > 0 && Number.isSafeInteger(q) ? q : null;
}

// Width of each ladder bar as a fraction of the largest level on either side,
// so the two sides share one scale.
export function barFractions(bids, asks) {
  const max = Math.max(0, ...bids.map((l) => l.qty), ...asks.map((l) => l.qty));
  const f = (l) => (max > 0 ? l.qty / max : 0);
  return { bids: bids.map(f), asks: asks.map(f) };
}

export function spread(snapshot) {
  const { bestBid, bestAsk } = snapshot;
  return bestBid != null && bestAsk != null ? bestAsk - bestBid : null;
}

// Add new trades (oldest first, as the engine reports them) to the front of
// the tape, newest on top, and keep at most `max`.
export function pushTrades(tape, trades, max) {
  return trades.slice().reverse().concat(tape).slice(0, max);
}
