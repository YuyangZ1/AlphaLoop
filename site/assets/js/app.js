// Site entry point. Each feature of AlphaLoop is one section module in
// ./sections/. A section declares the data files it needs and renders itself
// into its own <section> element; adding a feature to the site means adding
// one module and one line to SECTIONS. Nothing else changes.

import hero from "./sections/hero.js";
import overview from "./sections/overview.js";
import strategy from "./sections/strategy.js";
import attribution from "./sections/attribution.js";
import paper from "./sections/paper.js";
import engine from "./sections/engine.js";
import orderbook from "./sections/orderbook.js";
import itch from "./sections/itch.js";
import sweep from "./sections/sweep.js";
import engineering from "./sections/engineering.js";
import architecture from "./sections/architecture.js";
import contact from "./sections/contact.js";

const SECTIONS = [hero, overview, strategy, attribution, paper, engine, orderbook, itch, sweep, engineering, architecture, contact];

const cache = new Map();
function load(name) {
  if (!cache.has(name)) {
    cache.set(
      name,
      fetch(`data/${name}.json`).then((r) => {
        if (!r.ok) throw new Error(`data/${name}.json: HTTP ${r.status}`);
        return r.json();
      }),
    );
  }
  return cache.get(name);
}

async function main() {
  const main = document.getElementById("content");
  const nav = document.getElementById("nav-links");

  for (const section of SECTIONS) {
    const el = document.createElement("section");
    el.id = section.id;
    el.className = `section section--${section.id}`;
    main.append(el);
    if (section.nav) {
      const a = document.createElement("a");
      a.href = `#${section.id}`;
      a.textContent = section.nav;
      nav.append(a);
    }
  }

  await Promise.all(
    SECTIONS.map(async (section) => {
      const el = document.getElementById(section.id);
      try {
        const data = Object.fromEntries(
          await Promise.all((section.data || []).map(async (n) => [n, await load(n)])),
        );
        await section.render(el, data);
      } catch (err) {
        console.error(err);
        el.textContent = `This section could not be loaded (${err.message}).`;
        el.classList.add("section--error");
      }
    }),
  );

  // Keep the current section highlighted in the nav.
  const links = new Map([...nav.querySelectorAll("a")].map((a) => [a.hash.slice(1), a]));
  const io = new IntersectionObserver(
    (entries) => {
      for (const e of entries) {
        if (e.isIntersecting) {
          links.forEach((a, id) => a.classList.toggle("is-active", id === e.target.id));
        }
      }
    },
    { rootMargin: "-45% 0px -50% 0px" },
  );
  for (const id of links.keys()) io.observe(document.getElementById(id));

  if (location.hash) document.querySelector(location.hash)?.scrollIntoView();
}

main();
