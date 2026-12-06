// System architecture: the diagram from docs/architecture.svg, copied into the
// site by scripts/build_site.py.

import { h } from "../lib/chart.js";
import { sectionHeader } from "../lib/ui.js";

export default {
  id: "architecture",
  nav: "Architecture",
  render(el) {
    sectionHeader(el, {
      index: "05",
      eyebrow: "Architecture",
      title: "Data, research and execution",
      lede:
        "Market data is cleaned and cross-checked against CRSP. Research runs behind the in-sample / " +
        "out-of-sample lock. Execution plans orders, submits them to the broker and records every one in a " +
        "PostgreSQL audit trail.",
    });
    el.append(h("figure", { class: "diagram" },
      h("img", { src: "assets/architecture.svg", alt: "AlphaLoop architecture: data, leakage-proof research, and execution", loading: "lazy", width: "1280", height: "800" })));
  },
};
