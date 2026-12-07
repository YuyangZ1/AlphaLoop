// Live demo: the C++ order book compiled to WebAssembly (cpp/wasm/, built by
// scripts/build_wasm.sh). The visitor's orders go through the same matching
// code as the native engine and its tests; this module only draws the book.

import { h, barChart } from "../lib/chart.js";
import { num, int } from "../lib/format.js";
import { sectionHeader, card, segmented } from "../lib/ui.js";
import { ticksToPrice, parsePrice, parseQty, barFractions, spread, pushTrades } from "../lib/book.js";

const LEVELS = 8;          // price levels shown per side
const TAPE = 12;           // trades kept on the tape
const SEED = 7;            // the opening book is the same for every visitor
const SEED_ORDERS = 60;
const FLOW_OPS = 40;       // orders per "Simulate flow" click
const SPEED_OPS = 200_000; // timed operations in the speed test

export default {
  id: "orderbook",
  nav: "Live book",
  data: ["engine"],
  async render(el, { engine }) {
    sectionHeader(el, {
      index: "04",
      eyebrow: "Live demo · WebAssembly",
      title: "The same order book, running in your browser",
      lede:
        "The C++ engine above, compiled to WebAssembly from the same source files and tests. Place limit and " +
        "market orders against a seeded book and watch them match by price, then time. Every quantity on the " +
        "ladder is read from the engine.",
    });

    const loading = h("p", { class: "ob-status", text: "Loading the engine…" });
    el.append(loading);
    const { default: createOrderBook } = await import("../../wasm/orderbook.mjs");
    const wasm = await createOrderBook();
    loading.remove();

    const demo = new Demo(wasm);
    el.append(demo.root);
    el.append(speedTest(wasm, engine));
  },
};

class Demo {
  constructor(wasm) {
    this.wasm = wasm;
    this.side = "buy";
    this.type = "limit";
    this.root = h("div", { class: "ob-layout" });
    this.buildTicket();
    this.buildLadder();
    this.buildTape();
    this.reset();
  }

  reset() {
    this.session?.delete();
    this.session = new this.wasm.Session(SEED);
    this.session.seed(SEED_ORDERS);
    this.mine = [];   // ids of the visitor's orders that may still rest
    this.tape = [];
    this.message("");
    const snap = this.session.snapshot(1);
    this.priceInput.value = ticksToPrice(snap.bestBid);
    this.qtyInput.value = "100";
    this.refresh();
  }

  // ---- order ticket -------------------------------------------------------
  buildTicket() {
    this.priceInput = h("input", { id: "ob-price", type: "text", inputmode: "decimal", autocomplete: "off", spellcheck: "false" });
    this.qtyInput = h("input", { id: "ob-qty", type: "text", inputmode: "numeric", autocomplete: "off", spellcheck: "false" });
    this.submitBtn = h("button", { type: "submit", class: "button button--primary ob-submit" });
    this.msg = h("p", { class: "ob-msg", role: "status", "aria-live": "polite" });
    this.priceField = h("label", { class: "ob-field", for: "ob-price" }, h("span", { text: "Price" }), this.priceInput);

    const form = h("form", { class: "ob-form", novalidate: "" },
      h("div", { class: "ob-row" },
        segmented("Side", [{ value: "buy", label: "Buy" }, { value: "sell", label: "Sell" }], "buy", (v) => { this.side = v; this.syncTicket(); }),
        segmented("Order type", [{ value: "limit", label: "Limit" }, { value: "market", label: "Market" }], "limit", (v) => { this.type = v; this.syncTicket(); }),
      ),
      this.priceField,
      h("label", { class: "ob-field", for: "ob-qty" }, h("span", { text: "Quantity" }), this.qtyInput),
      this.submitBtn,
      this.msg,
    );
    form.addEventListener("submit", (ev) => { ev.preventDefault(); this.place(); });

    const flowBtn = h("button", { type: "button", class: "button ob-small", text: `Simulate ${FLOW_OPS} orders` });
    flowBtn.addEventListener("click", () => this.flow());
    const resetBtn = h("button", { type: "button", class: "button ob-small", text: "Reset book" });
    resetBtn.addEventListener("click", () => this.reset());

    this.mineList = h("ul", { class: "ob-mine" });
    this.root.append(card("Order ticket", form,
      h("div", { class: "ob-actions" }, flowBtn, resetBtn),
      h("h4", { class: "ob-subhead", text: "Your resting orders" }),
      this.mineList));
    this.syncTicket();
  }

  syncTicket() {
    if (!this.submitBtn) return;
    const market = this.type === "market";
    this.priceField.classList.toggle("is-disabled", market);
    this.priceInput.disabled = market;
    this.submitBtn.textContent = `Place ${this.type} ${this.side} order`;
  }

  place() {
    const qty = parseQty(this.qtyInput.value);
    if (qty == null) return this.message("Enter a whole-number quantity.", true);
    let price = 0;
    if (this.type === "limit") {
      price = parsePrice(this.priceInput.value);
      if (price == null) return this.message("Enter a price such as 100.05.", true);
    }
    const r = this.session.submit(this.side, this.type, price, qty);
    if (!r.ok) return this.message(r.error.charAt(0).toUpperCase() + r.error.slice(1) + ".", true);
    if (r.rested > 0) this.mine.push(r.id);
    this.record(r.trades);
    this.message(describe(r, this.type, price, qty));
    this.refresh(new Set(r.trades.map((t) => t.price)));
  }

  flow() {
    const r = this.session.flow(FLOW_OPS);
    this.record(r.trades);
    this.message(`${r.submitted} orders and ${r.cancelled} cancels from simulated traders; ${r.trades.length} trades.`);
    this.refresh(new Set(r.trades.map((t) => t.price)));
  }

  cancel(id) {
    const ok = this.session.cancel(id);
    this.message(ok ? `Cancelled order #${id}.` : `Order #${id} is no longer on the book.`);
    this.refresh();
  }

  record(trades) {
    this.tape = pushTrades(this.tape, trades, TAPE);
    this.fresh = trades.length;
  }

  message(text, error = false) {
    this.msg.textContent = text;
    this.msg.classList.toggle("is-error", error);
  }

  // ---- ladder ------------------------------------------------------------
  buildLadder() {
    this.stats = h("dl", { class: "ob-stats" });
    this.ladder = h("div", { class: "ob-ladder", role: "table", "aria-label": "Order book depth" });
    this.root.append(card("Order book", this.stats, this.ladder,
      h("p", { class: "ob-hint", text: "Select a price level to use its price in the ticket." })));
  }

  // ---- tape -------------------------------------------------------------
  buildTape() {
    this.tapeList = h("ol", { class: "ob-tape", "aria-label": "Recent trades, newest first" });
    this.root.append(card("Trades", h("div", { class: "ob-tape-head", "aria-hidden": "true" },
      h("span", { text: "Price" }), h("span", { text: "Qty" }), h("span", { text: "Aggressor" })), this.tapeList));
  }

  refresh(touched = new Set()) {
    const snap = this.session.snapshot(LEVELS);
    this.mine = this.mine.filter((id) => this.session.order(id) != null);
    const mineOrders = this.mine.map((id) => this.session.order(id));
    const minePrices = new Set(mineOrders.map((o) => `${o.side}:${o.price}`));

    // Stats
    const sp = spread(snap);
    this.stats.replaceChildren(
      ...stat("Best bid", snap.bestBid != null ? ticksToPrice(snap.bestBid) : "—"),
      ...stat("Best ask", snap.bestAsk != null ? ticksToPrice(snap.bestAsk) : "—"),
      ...stat("Spread", sp != null ? ticksToPrice(sp) : "—"),
      ...stat("Resting orders", int(snap.orders)),
    );

    // Ladder: asks from worst to best, the spread, then bids from best to worst.
    const frac = barFractions(snap.bids, snap.asks);
    const rows = [h("div", { class: "ob-lrow ob-lhead", role: "row" },
      h("span", { role: "columnheader", text: "Side" }), h("span", { role: "columnheader", text: "Price" }),
      h("span", { role: "columnheader", text: "Size" }), h("span", { role: "columnheader", text: "Orders" }))];
    const level = (l, side, f) => {
      const own = minePrices.has(`${side}:${l.price}`);
      const row = h("div", {
        class: `ob-lrow ob-level ob-level--${side}${touched.has(l.price) ? " is-touched" : ""}`,
        role: "row", tabindex: "0",
        "aria-label": `${side === "buy" ? "Bid" : "Ask"} ${ticksToPrice(l.price)}, size ${l.qty}, ${l.orders} orders${own ? ", includes your order" : ""}`,
        style: `--fill:${(f * 100).toFixed(1)}%`,
      },
        h("span", { class: "ob-side", text: side === "buy" ? "Bid" : "Ask" }),
        h("span", { class: "ob-price", text: ticksToPrice(l.price) }),
        h("span", { class: "ob-size", text: int(l.qty) }),
        h("span", { class: "ob-orders" }, own ? h("span", { class: "ob-you", text: "you" }) : null, h("span", { text: String(l.orders) })),
      );
      const pick = () => { this.priceInput.value = ticksToPrice(l.price); this.priceInput.focus(); };
      row.addEventListener("click", pick);
      row.addEventListener("keydown", (ev) => { if (ev.key === "Enter" || ev.key === " ") { ev.preventDefault(); pick(); } });
      return row;
    };
    for (let i = snap.asks.length - 1; i >= 0; i--) rows.push(level(snap.asks[i], "sell", frac.asks[i]));
    rows.push(h("div", { class: "ob-lrow ob-spread", role: "row" },
      h("span", { role: "cell", text: sp != null ? `Spread ${ticksToPrice(sp)}` : "One side is empty" })));
    snap.bids.forEach((l, i) => rows.push(level(l, "buy", frac.bids[i])));
    this.ladder.replaceChildren(...rows);

    // Your orders
    this.mineList.replaceChildren(...(mineOrders.length ? mineOrders.map((o) => {
      const btn = h("button", { type: "button", class: "ob-cancel", text: "Cancel", "aria-label": `Cancel order ${o.id}` });
      btn.addEventListener("click", () => this.cancel(o.id));
      return h("li", {},
        h("span", { class: `ob-dot ob-dot--${o.side}`, "aria-hidden": "true" }),
        h("span", { text: `#${o.id} ${o.side === "buy" ? "Buy" : "Sell"} ${int(o.remaining)} @ ${ticksToPrice(o.price)}` }),
        btn);
    }) : [h("li", { class: "ob-empty", text: "None. Limit orders that do not fully fill rest here." })]));

    // Tape
    this.tapeList.replaceChildren(...(this.tape.length ? this.tape.map((t, i) => h("li", { class: i < (this.fresh || 0) ? "is-new" : "" },
      h("span", { text: ticksToPrice(t.price) }),
      h("span", { text: int(t.qty) }),
      h("span", { class: "ob-aggr" }, h("span", { class: `ob-dot ob-dot--${t.aggressor}`, "aria-hidden": "true" }), h("span", { text: t.aggressor === "buy" ? "Buy" : "Sell" })),
    )) : [h("li", { class: "ob-empty", text: "No trades yet. Cross the spread to trade." })]));
    this.fresh = 0;
  }
}

function stat(label, value) {
  return [h("dt", { text: label }), h("dd", { text: value })];
}

function describe(r, type, price, qty) {
  const parts = [];
  if (r.filled > 0) {
    const n = r.trades.length;
    const avg = r.trades.reduce((s, t) => s + t.price * t.qty, 0) / r.filled;
    parts.push(`Filled ${int(r.filled)} in ${n} trade${n === 1 ? "" : "s"} at an average ${ticksToPrice(Math.round(avg))}`);
  }
  if (r.rested > 0) parts.push(`${int(r.rested)} resting at ${ticksToPrice(price)} as order #${r.id}`);
  if (type === "market" && r.filled < qty) {
    parts.push(`${int(qty - r.filled)} unfilled: market orders never rest`);
  }
  return parts.join("; ") + ".";
}

// ---- in-browser speed test --------------------------------------------------
function speedTest(wasm, engine) {
  const out = h("div", { class: "ob-speed-result" });
  const btn = h("button", { type: "button", class: "button button--primary", text: `Run ${int(SPEED_OPS)} orders` });
  const body = h("div", { class: "ob-speed" },
    h("p", { class: "ob-speed-text", text:
      "Runs the benchmark's order flow (45% limit, 8% market, 47% cancel) through the std::map baseline and the " +
      "optimized book, here in your browser. Results depend on your device and WebAssembly is slower than native " +
      `code; the native figure on an Apple M1 is ${num(engine.final.mops, 1)}M ops/s. Both books must produce the same trades.` }),
    btn, out);
  btn.addEventListener("click", () => {
    btn.disabled = true;
    btn.textContent = "Running…";
    // Let the button repaint before the synchronous run.
    setTimeout(() => {
      const r = wasm.speedTest(SPEED_OPS, 42);
      out.replaceChildren();
      btn.disabled = false;
      btn.textContent = "Run again";
      if (!(r.baseline.seconds > 0 && r.optimized.seconds > 0)) {
        out.append(h("p", { class: "ob-speed-summary", text: "This browser's clock is too coarse to time the run." }));
        return;
      }
      barChart(out, {
        items: [
          { label: "Baseline", sub: "std::map book", value: r.baseline.mops },
          { label: "Optimized", sub: "final engine", value: r.optimized.mops },
        ],
        format: (v) => `${num(v, 1)}M`,
        color: "var(--series-1)",
        accent: 1,
        valueHeader: "M ops/s",
        seriesName: "Throughput in this browser",
        label: "Throughput measured in this browser, million operations per second",
        tableCaption: "Show values",
      });
      const same = r.baseline.checksum === r.optimized.checksum;
      out.append(h("p", { class: "ob-speed-summary", text:
        `${num(r.optimized.mops / r.baseline.mops, 1)}× faster on this device, ${int(r.ops)} operations at about ` +
        `${int(r.depthMean)} resting orders. ` +
        (same ? `Both books produced identical trades (checksum ${int(r.optimized.checksum)}).`
              : "The two books produced different trades.") }));
    }, 30);
  });
  return card("Speed test in your browser", body);
}
