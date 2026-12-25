"""
Time the multi-threaded ITCH replay (cpp/bench/itch_parallel.cpp) on one day
(docs/cpp/DECISIONS.md, D-025).

    python -m scripts.itch_parallel_bench --file /path/01302019.NASDAQ_ITCH50.gz \
        --counts /path/counts.txt              # all runs
    python -m scripts.itch_parallel_bench --summary

Configurations: the whole day on one thread (serial); the books alone with
1, 2, 4 and 8 threads (books); the whole day with one decoding thread and 1,
2, 4 and 8 book threads (pipeline). Each round runs every configuration once,
in order, so heat and background load fall on all of them alike; between runs
the machine rests for --rest seconds. Each run's JSON goes under
data/itch/derived/parallel/<day>/, with a record of the machine. Times are
medians over the rounds; every run must report a consistent replay.
--only reruns some modes (say, after a change that touches only them).
"""

from __future__ import annotations

import argparse
import json
import platform
import re
import statistics
import subprocess
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "data" / "itch" / "derived" / "parallel"
BIN = ROOT / "cpp" / "build" / "itch_parallel"
THREADS = [1, 2, 4, 8]


def configs() -> list[tuple[str, int]]:
    out = [("serial", 1)]
    out += [("books", n) for n in THREADS]
    out += [("pipeline", n) for n in THREADS]
    return out


def name(mode: str, threads: int) -> str:
    return f"{mode}_t{threads}"


def machine() -> dict:
    def sh(cmd: list[str]) -> str:
        try:
            return subprocess.run(cmd, capture_output=True, text=True).stdout.strip()
        except OSError:
            return ""

    rec: dict[str, object] = {"platform": platform.platform(), "machine": platform.machine()}
    if platform.system() == "Darwin":
        for key in ["hw.model", "machdep.cpu.brand_string", "hw.perflevel0.physicalcpu",
                    "hw.perflevel1.physicalcpu", "hw.memsize"]:
            rec[key] = sh(["sysctl", "-n", key])
        rec["power"] = sh(["pmset", "-g", "batt"]).splitlines()[:1]
        rec["low_power_mode"] = re.search(r"lowpowermode\s+1", sh(["pmset", "-g"])) is not None
    rec["compiler"] = sh(["c++", "--version"]).splitlines()[:1]
    return rec


def run_all(file: Path, counts: Path, day: str, rounds: int, rest: float, only: set[str]) -> None:
    out = OUT / day
    out.mkdir(parents=True, exist_ok=True)
    (out / "machine.json").write_text(json.dumps(machine(), indent=2) + "\n")
    for r in range(1, rounds + 1):
        for mode, n in configs():
            if only and mode not in only:
                continue
            js = out / f"{name(mode, n)}_r{r}.json"
            if js.exists():
                continue
            cmd = [str(BIN), str(file), "--mode", mode, "--json", str(js)]
            if mode != "serial":
                cmd += ["--threads", str(n), "--plan", "balanced", "--counts", str(counts)]
            t0 = time.time()
            p = subprocess.run(cmd, capture_output=True, text=True)
            rec = json.loads(js.read_text()) if js.exists() else {}
            rec["started_at"] = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(t0))
            rec["round"] = r
            js.write_text(json.dumps(rec, indent=2) + "\n")
            print(f"[{time.strftime('%H:%M:%S')}] round {r} {name(mode, n)}: exit {p.returncode}, "
                  f"wall {rec.get('wall_seconds', 0):.1f} s, books {rec.get('book_seconds', 0):.1f} s", flush=True)
            if p.returncode != 0:
                raise SystemExit(f"run failed: {p.stderr[-2000:]}")
            time.sleep(rest)


def summary(day: str) -> dict:
    out = OUT / day
    rows = {}
    for mode, n in configs():
        runs = [json.loads(p.read_text()) for p in sorted(out.glob(f"{name(mode, n)}_r*.json"))]
        if not runs:
            continue
        assert all(r["consistent"] for r in runs), f"{name(mode, n)}: a run is not consistent"
        key = "book_seconds" if mode == "books" else "wall_seconds"
        times = [r[key] for r in runs]
        busy = [max(r["shard_busy_seconds"]) / statistics.mean(r["shard_busy_seconds"])
                for r in runs if r["shard_busy_seconds"]]
        rows[name(mode, n)] = {
            "mode": mode, "threads": n, "runs": len(runs), "seconds": times,
            "median": statistics.median(times),
            "imbalance": statistics.median(busy) if busy else None,
            "peak_rss_mb": max(r["peak_rss_bytes"] for r in runs) / 1e6,
        }
    for mode, base in [("books", "books_t1"), ("pipeline", "serial_t1")]:
        for n in THREADS:
            k = name(mode, n)
            if k in rows and base in rows:
                rows[k]["speedup"] = rows[base]["median"] / rows[k]["median"]
    print(f"{'config':<14}{'runs':>5}{'median s':>10}{'speed-up':>10}{'busiest/mean':>14}  seconds")
    for k, v in rows.items():
        sp = f"{v['speedup']:.2f}x" if "speedup" in v else "-"
        imb = f"{v['imbalance']:.3f}" if v["imbalance"] else "-"
        print(f"{k:<14}{v['runs']:>5}{v['median']:>10.2f}{sp:>10}{imb:>14}  "
              + " · ".join(f"{s:.2f}" for s in v["seconds"]))
    return rows


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--file", type=Path)
    ap.add_argument("--counts", type=Path)
    ap.add_argument("--day", default="2019-01-30")
    ap.add_argument("--rounds", type=int, default=3)
    ap.add_argument("--rest", type=float, default=15.0, help="seconds between runs")
    ap.add_argument("--only", default="", help="modes to run, comma-separated (default: all)")
    ap.add_argument("--summary", action="store_true")
    a = ap.parse_args()
    if a.summary:
        summary(a.day)
        return
    if a.file is None or a.counts is None:
        ap.error("--file and --counts are needed to run")
    run_all(a.file, a.counts, a.day, a.rounds, a.rest, {m for m in a.only.split(",") if m})
    summary(a.day)


if __name__ == "__main__":
    main()
