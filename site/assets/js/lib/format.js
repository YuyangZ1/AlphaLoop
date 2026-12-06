// Number and date formatting shared by every section.

export function pct(v, digits = 1, signed = false) {
  if (v == null || Number.isNaN(v)) return "—";
  // Rounding through Number() drops the sign of a rounded zero: never "−0.0%".
  const r = Number((v * 100).toFixed(digits));
  return (signed && r > 0 ? "+" : "") + r.toFixed(digits).replace("-", "−") + "%";
}

export function num(v, digits = 2) {
  if (v == null || Number.isNaN(v)) return "—";
  return Number(v.toFixed(digits)).toFixed(digits).replace("-", "−");
}

// Whole numbers with thousands separators: 200000 -> "200,000".
export function int(v) {
  if (v == null || Number.isNaN(v)) return "—";
  return Math.round(v).toLocaleString("en-US").replace("-", "−");
}

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

// "2026-01-30" -> "Jan 30, 2026"; "short" -> "Jan 30"; "month" -> "Jan ’26"
export function date(iso, style = "long") {
  const [y, m, d] = iso.split("-").map(Number);
  const mon = MONTHS[m - 1];
  if (style === "month") return `${mon} ’${String(y).slice(2)}`;
  if (style === "short") return `${mon} ${d}`;
  return `${mon} ${d}, ${y}`;
}
