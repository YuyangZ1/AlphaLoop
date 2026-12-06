// Closing section: who built AlphaLoop and how to reach them.

import { h } from "../lib/chart.js";
import { sectionHeader } from "../lib/ui.js";
import { AUTHOR, LINKS } from "../profile.js";

export default {
  id: "contact",
  nav: "Contact",
  render(el) {
    sectionHeader(el, {
      index: "06",
      eyebrow: "Contact",
      title: AUTHOR,
      lede: "Designed and built AlphaLoop end to end: data pipeline, research, execution, and the C++ matching engine.",
    });
    const list = h("ul", { class: "contact-links" });
    for (const l of LINKS) {
      const a = h("a", { class: "contact-card", href: l.href },
        h("span", { class: "contact-label", text: l.label }),
        h("span", { class: "contact-value", text: l.display }),
        h("span", { class: "contact-arrow", "aria-hidden": "true", text: l.id === "email" ? "→" : "↗" }));
      if (l.id !== "email") {
        a.target = "_blank";
        a.rel = "noopener";
      }
      list.append(h("li", {}, a));
    }
    el.append(list);
  },
};
