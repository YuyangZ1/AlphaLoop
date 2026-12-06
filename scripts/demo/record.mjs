// Records the live order book section as PNG frames for docs/demo.gif.
//
//   scripts/build_wasm.sh && python -m scripts.build_site
//   python -m http.server -d _site 8765 &
//   "<chrome>" --headless=new --hide-scrollbars --remote-debugging-port=9333 \
//       --user-data-dir="$(mktemp -d)" about:blank &
//   mkdir frames && node scripts/demo/record.mjs http://localhost:8765/ frames
//   python scripts/demo/make_gif.py frames docs/demo.gif 880 160
//
// Drives the page over the Chrome DevTools protocol (Node 22's built-in
// WebSocket): a crossing limit order, a resting order, a market order,
// simulated flow, then the speed test. The opening book is seeded, so every
// recording shows the same orders; speed-test figures depend on the machine.
const [url, out] = process.argv.slice(2);
const fs = await import("node:fs");
const list = await (await fetch("http://127.0.0.1:9333/json/list")).json();
const ws = new WebSocket(list.find((t) => t.type === "page").webSocketDebuggerUrl);
await new Promise((r) => ws.addEventListener("open", r));
let id = 0; const pending = new Map();
ws.addEventListener("message", (e) => { const m = JSON.parse(e.data); if (m.id && pending.has(m.id)) { pending.get(m.id)(m); pending.delete(m.id); } });
const send = (method, params = {}) => new Promise((r) => { const i = ++id; pending.set(i, r); ws.send(JSON.stringify({ id: i, method, params })); });
const ev = async (expr) => (await send("Runtime.evaluate", { expression: expr, awaitPromise: true, returnByValue: true })).result.result.value;
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
await send("Network.enable"); await send("Network.setCacheDisabled", { cacheDisabled: true });
await send("Emulation.setDeviceMetricsOverride", { width: 1200, height: 900, deviceScaleFactor: 1, mobile: false });
await send("Page.navigate", { url }); await sleep(3000);
await ev(`document.querySelector(".topbar").style.display = "none"; true`);

const box = async (sel) => ev(`(() => { const r = document.querySelector(${JSON.stringify(sel)}).getBoundingClientRect(); return { x: r.left + scrollX, y: r.top + scrollY, w: r.width, h: r.height }; })()`);
const head = await box("#orderbook .section-head");
const layout = await box("#orderbook .ob-layout");
const W = 1200;
const Y = Math.round(head.y - 36);
const H = Math.round(layout.y + layout.h + 28 - Y);
let n = 0; const frames = [];
async function shot(ms, y = Y) {
  const s = await send("Page.captureScreenshot", { format: "png", captureBeyondViewport: true, clip: { x: 0, y, width: W, height: H, scale: 1 } });
  const f = `f${String(n++).padStart(3, "0")}.png`;
  fs.writeFileSync(`${out}/${f}`, Buffer.from(s.result.data, "base64"));
  frames.push({ file: f, ms });
}
const js = (code) => ev(`(async () => { const sec = document.getElementById("orderbook"); const $ = (s) => sec.querySelector(s); const $$ = (s) => [...sec.querySelectorAll(s)]; ${code} })()`);
async function type(inputId, text) {
  await js(`const i = document.getElementById("${inputId}"); i.value = ""; i.focus();`);
  for (const ch of text) { await js(`document.getElementById("${inputId}").value += ${JSON.stringify(ch)};`); await shot(90); }
}

await shot(1800);                                   // opening book
// 1. A buy limit order through the best ask: sweeps the touch, rests the rest.
const ask = await js(`return $$(".ob-stats dd")[1].textContent;`);
await type("ob-price", ask);
await type("ob-qty", "1000");
await shot(500);
await js(`$(".ob-submit").click();`);
for (let i = 0; i < 4; i++) { await sleep(120); await shot(i < 3 ? 160 : 2600); }
// 2. A resting sell above the touch: marked "you" on the ladder.
await js(`$$(".segmented")[0].querySelectorAll("button")[1].click();`); await shot(500);
await type("ob-price", "100.06");
await type("ob-qty", "250");
await js(`$(".ob-submit").click();`); await sleep(100); await shot(2400);
// 3. A market sell: hits the bids.
await js(`$$(".segmented")[1].querySelectorAll("button")[1].click();`); await shot(500);
await type("ob-qty", "300");
await js(`$(".ob-submit").click();`);
for (let i = 0; i < 3; i++) { await sleep(120); await shot(i < 2 ? 160 : 2400); }
// 4. Simulated traders.
for (let k = 0; k < 3; k++) {
  await js(`$$(".ob-actions button")[0].click();`);
  for (let i = 0; i < 2; i++) { await sleep(120); await shot(i === 0 ? 200 : 1100); }
}
await shot(1200);
// 5. Speed test, same frame size, scrolled to the speed card.
const card = await box("#orderbook > .card");
const y2 = Math.round(card.y - 36);
await shot(1400, y2);
await js(`$(".ob-speed .button").click(); await new Promise(r => setTimeout(r, 2500));`);
await shot(4500, y2);
fs.writeFileSync(`${out}/frames.json`, JSON.stringify({ W, H, frames }, null, 1));
console.log("frames", frames.length, "size", W, H);
ws.close();
