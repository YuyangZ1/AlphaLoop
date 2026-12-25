// Engineering: tests, mutation testing and CI. Data: data/engineering.json.

import { h } from "../lib/chart.js";
import { sectionHeader, statTiles, card, more } from "../lib/ui.js";

const CI_JOBS = [
  { name: "C++ · GCC 13", detail: "Release build, warnings as errors, unit and differential tests, benchmark smoke run" },
  { name: "C++ · Clang 18", detail: "The same build and tests with a second compiler" },
  { name: "C++ · ASan + UBSan", detail: "Debug build under sanitizers; any report fails the run" },
  { name: "C++ · ThreadSanitizer", detail: "The multi-threaded replay's tests under ThreadSanitizer; any data race fails the run" },
  { name: "Python 3.11", detail: "ruff and mypy, then builds the C++ backtest kernel and runs pytest against PostgreSQL 16 and Redis 7 service containers" },
  { name: "Site · Node 22", detail: "Order book built for WebAssembly, JavaScript tests, site build" },
  { name: "Deploy · GitHub Pages", detail: "On main only, after all six jobs pass: publishes the site built and tested above" },
];

const GUARDS = [
  ["No look-ahead", "Changing prices after date t, or inside the skipped month, leaves the signal on t unchanged."],
  ["Locked holdout", "Out-of-sample loaders refuse to read anything without acknowledge_lock=True."],
  ["Clean split", "Every in-sample date precedes every out-of-sample date, with no overlap."],
  ["Backtest accounting", "NAV, weight drift and costs match a hand calculation; new weights earn nothing on their first day."],
  ["C++ matches Python", "The backtest kernel picks the same names and produces the same daily NAV as the Python reference, on random and real panels."],
  ["Idempotent replay", "Replaying a run resubmits only orders that never executed, never partial fills."],
  ["Atomic rate limit", "16 threads hitting the Redis token bucket at once are granted exactly its capacity."],
];

export default {
  id: "engineering",
  nav: "Engineering",
  data: ["engineering"],
  render(el, { engineering: e }) {
    sectionHeader(el, {
      index: "08",
      eyebrow: "Engineering",
      title: "Tests that are checked to fail",
      lede:
        "Each suite was mutation-tested: realistic bugs were planted one at a time, and the suite had to " +
        "catch every one. CI runs everything on every pull request, and this page is published only when all of it passes.",
    });

    const py = e.python_tests.unit + e.python_tests.integration;
    el.append(statTiles([
      { label: "C++ tests", value: String(e.cpp_tests), note: "GoogleTest, incl. differential tests" },
      { label: "Python tests", value: String(py), note: `${e.python_tests.unit} unit · ${e.python_tests.integration} integration` },
      { label: "C++ mutants caught", value: `${e.mutation.cpp[0]}/${e.mutation.cpp[1]}`, note: "matching engine" },
      { label: "Python mutants caught", value: `${e.mutation.python[0]}/${e.mutation.python[1]}`, note: "research and execution pipeline" },
    ]));

    const guards = h("ul", { class: "guards" });
    for (const [t, d] of GUARDS) guards.append(h("li", {}, h("strong", { text: t }), h("span", { text: d })));

    const jobs = h("ul", { class: "jobs" });
    for (const j of CI_JOBS) jobs.append(h("li", {}, h("span", { class: "job-dot", "aria-hidden": "true" }), h("div", {}, h("strong", { text: j.name }), h("span", { text: j.detail }))));

    const badge = h("a", { class: "ci-badge", href: "https://github.com/YuyangZ1/AlphaLoop/actions/workflows/ci.yml" });
    badge.append(h("img", { src: "https://github.com/YuyangZ1/AlphaLoop/actions/workflows/ci.yml/badge.svg", alt: "CI status", height: "20" }));

    el.append(more("what the tests guarantee, the CI pipeline", [h("div", { class: "grid grid--2" },
      card("What the Python tests guarantee", guards),
      card("Continuous integration and deployment", jobs, badge),
    )]));
  },
};
