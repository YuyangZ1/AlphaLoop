// System architecture: the diagram from docs/architecture.svg, copied into the
// site by scripts/build_site.py.

import { h } from "../lib/chart.js";
import { sectionHeader } from "../lib/ui.js";

export default {
  id: "architecture",
  nav: "Architecture",
  render(el) {
    sectionHeader(el, {
      index: "09",
      eyebrow: "Architecture",
      title: "Data, research, execution and order books",
      lede:
        "Market data is cleaned and cross-checked against CRSP. Research runs behind the in-sample / " +
        "out-of-sample lock. Every weekday after the close, the frozen strategy rebuilds its targets from " +
        "fresh bars, orders go to the paper account, and orders and fills are kept in a ledger. Apart from the " +
        "strategy, the C++ order books rebuild NASDAQ trading days from the exchange's own feed.",
    });
    el.append(h("figure", { class: "diagram" },
      h("img", { src: "assets/architecture.svg", alt: "AlphaLoop architecture: data, leakage-tested research, execution, and NASDAQ order books rebuilt in C++", loading: "lazy", width: "1280", height: "932" })));
  },
};
