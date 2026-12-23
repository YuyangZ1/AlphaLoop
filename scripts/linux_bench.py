"""Summarize a Linux benchmark run (.github/workflows/bench-linux.yml).

    python3 -m scripts.linux_bench <results dir> [--json summary.json] [--expect-events N]

The results directory holds what the workflow writes:

- machine.txt                  lscpu, compiler and kernel, as captured
- engine_r<N>.txt              engine_bench --impl all --runs 5, round N
- itch_<opt|map>_r<N>.json     itch_bench, throughput runs, round N
- itch_<opt|map>_latency.json  itch_bench --latency, one run each

Prints a Markdown summary (the workflow appends it to the job summary) and,
with --json, writes the figures the docs quote. Every figure is a median
across rounds; the speed-up is the ratio of the medians, the same rule as
docs/cpp/BENCHMARKS.md. Exits 1 if any run was inconsistent, if the
implementations disagree on the trade checksum, if a book or an
implementation is missing, if the two books ran a different number of
rounds, or if a day's runs did not all apply the same messages, or (with --expect-events) if they applied
another number of book messages than the day is known to hold.
"""

from __future__ import annotations

import argparse
import json
import re
import statistics
import sys
from pathlib import Path

ENGINE_LINE = re.compile(
    r"^(?P<impl>MapOrderBook|OrderBook\+buf|OrderBook)\s+(?P<mops>[\d.]+) Mops/s \| all p50\s+(?P<p50>\d+)"
    r" p99\s+(?P<p99>\d+) p99\.9\s+(?P<p999>\d+) .*checksum (?P<checksum>\d+)$"
)
IMPL_NAMES = {"MapOrderBook": "map", "OrderBook": "opt", "OrderBook+buf": "opt-buf"}


def parse_engine(text: str) -> dict[str, dict]:
    """One engine_bench round: figures per implementation."""
    out = {}
    for line in text.splitlines():
        m = ENGINE_LINE.match(line.strip())
        if m:
            out[IMPL_NAMES[m["impl"]]] = {
                "mops": float(m["mops"]),
                "p50": int(m["p50"]),
                "p99": int(m["p99"]),
                "p999": int(m["p999"]),
                "checksum": int(m["checksum"]),
            }
    return out


def cpu_model(machine: str) -> str:
    for line in machine.splitlines():
        if line.strip().startswith("Model name:"):
            return line.split(":", 1)[1].strip()
    return "unknown"


def summarize(d: Path, expect_events: int | None = None) -> tuple[dict, list[str]]:
    problems: list[str] = []
    machine = (d / "machine.txt").read_text() if (d / "machine.txt").exists() else ""

    rounds = [parse_engine(p.read_text()) for p in sorted(d.glob("engine_r*.txt"))]
    engine = {}
    for impl in ("map", "opt", "opt-buf"):
        rs = [r[impl] for r in rounds if impl in r]
        if not rs:
            continue
        engine[impl] = {
            "mops_median": statistics.median(r["mops"] for r in rs),
            "mops_runs": [r["mops"] for r in rs],
            "p99_median": statistics.median(r["p99"] for r in rs),
            "p999_median": statistics.median(r["p999"] for r in rs),
        }
    checksums = {r[i]["checksum"] for r in rounds for i in r}
    if len(checksums) > 1:
        problems.append(f"engine_bench checksums differ: {sorted(checksums)}")

    itch = {}
    for book in ("opt", "map"):
        runs = [json.loads(p.read_text()) for p in sorted(d.glob(f"itch_{book}_r*.json"))]
        if not runs:
            continue
        itch[book] = {
            "median_seconds": statistics.median(r["book_seconds"] for r in runs),
            "runs": [r["book_seconds"] for r in runs],
            "m_events_per_s": statistics.median(r["m_events_per_s"] for r in runs),
            "peak_rss_mb": max(r["peak_rss_bytes"] for r in runs) / 1e6,
            "events": runs[0]["events"],
        }
        lat = d / f"itch_{book}_latency.json"
        if lat.exists():
            itch[book]["latency_ns"] = json.loads(lat.read_text())["latency_ns"]
            runs.append(json.loads(lat.read_text()))
        if not all(r["consistent"] for r in runs):
            problems.append(f"itch_bench {book}: a run was not consistent")
        if len({r["events"] for r in runs}) > 1:
            problems.append(f"itch_bench {book}: runs applied different message counts")
    if itch and set(itch) != {"opt", "map"}:
        problems.append(f"itch_bench: results for {', '.join(sorted(itch))} only; both books are needed")
    elif len({len(b["runs"]) for b in itch.values()}) > 1:
        problems.append("itch_bench: the two books ran a different number of rounds")
    if engine and set(engine) != {"map", "opt", "opt-buf"}:
        problems.append(f"engine_bench: results for {', '.join(sorted(engine))} only")
    if len({b["events"] for b in itch.values()}) > 1:
        problems.append("itch_bench: the two books applied different message counts")
    if expect_events is not None:
        for book, b in itch.items():
            if b["events"] != expect_events:
                problems.append(f"itch_bench {book}: {b['events']:,} book messages, expected {expect_events:,}")

    summary = {
        "cpu": cpu_model(machine),
        "engine_rounds": len(rounds),
        "engine": engine,
        "engine_checksum": checksums.pop() if len(checksums) == 1 else None,
        "itch_rounds": len(itch.get("opt", {}).get("runs", [])),
        "itch": itch,
    }
    if "opt-buf" in engine and "map" in engine:
        summary["engine_speedup"] = engine["opt-buf"]["mops_median"] / engine["map"]["mops_median"]
    if "opt" in itch and "map" in itch:
        summary["itch_speedup"] = itch["map"]["median_seconds"] / itch["opt"]["median_seconds"]
    return summary, problems


def markdown(s: dict, problems: list[str]) -> str:
    lines = ["## Linux benchmark", "", f"CPU: {s['cpu']}", ""]
    if s["engine"]:
        lines += [f"### Generated flow (engine_bench, {s['engine_rounds']} rounds, medians)", "",
                  "| Implementation | M ops/s | Runs | p99 ns | p99.9 ns |", "|---|---:|---|---:|---:|"]
        for impl, e in s["engine"].items():
            runs = " · ".join(f"{x:.2f}" for x in e["mops_runs"])
            lines.append(f"| {impl} | {e['mops_median']:.2f} | {runs} | {e['p99_median']:.0f} | {e['p999_median']:.0f} |")
        if "engine_speedup" in s:
            lines += ["", f"Buffered OrderBook over MapOrderBook: **{s['engine_speedup']:.2f}×**"]
        lines.append("")
    if s["itch"]:
        lines += [f"### NASDAQ day (itch_bench, {s['itch_rounds']} rounds, medians)", "",
                  "| Book | Books alone | Runs | M messages/s | Peak memory |", "|---|---:|---|---:|---:|"]
        for book, b in s["itch"].items():
            runs = " · ".join(f"{x:.2f}" for x in b["runs"])
            lines.append(f"| {book} | {b['median_seconds']:.2f} s | {runs} | {b['m_events_per_s']:.2f} | "
                         f"{b['peak_rss_mb']:,.0f} MB |")
        if "itch_speedup" in s:
            lines += ["", f"OrderBook over MapOrderBook on the day: **{s['itch_speedup']:.2f}×**"]
        lines.append("")
    lines += ["### Checks", ""] + ([f"- FAILED: {p}" for p in problems] or ["- all runs consistent"])
    return "\n".join(lines) + "\n"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("results", type=Path)
    ap.add_argument("--json", type=Path)
    ap.add_argument("--expect-events", type=int)
    a = ap.parse_args()
    s, problems = summarize(a.results, a.expect_events)
    sys.stdout.write(markdown(s, problems))
    if a.json:
        a.json.write_text(json.dumps({**s, "problems": problems}, indent=2) + "\n")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
