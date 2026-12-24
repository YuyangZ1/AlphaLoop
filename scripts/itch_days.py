"""
Run the ITCH tools on every public NASDAQ day that fits on the disk
(docs/cpp/DECISIONS.md, D-023).

    python -m scripts.itch_days --tmp /path/outside/the/repo   # process every day
    python -m scripts.itch_days --tmp ... --days 07302019       # one day
    python -m scripts.itch_days --summary                       # table of results

For each day: download into --tmp, check its size and integrity, run
itch_stats, itch_replay, itch_audit (MapOrderBook alongside) and itch_bench
(OrderBook and MapOrderBook, three alternating runs), keep each tool's JSON
under data/itch/derived/days/<day>/, and delete the file. A day whose
summary.json exists is skipped, so an interrupted run resumes.

The raw feed is never kept or committed (D-017); the JSON files hold
aggregates only.
"""

from __future__ import annotations

import argparse
import json
import statistics
import subprocess
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "data" / "itch" / "derived" / "days"
BIN = ROOT / "cpp" / "build"
BASE = "https://emi.nasdaq.com/ITCH/Nasdaq%20ITCH/"

# The day files of D-023: (date, file name, compressed bytes as listed).
DAYS = [
    ("2019-01-30", "01302019.NASDAQ_ITCH50.gz", 4764426091),
    ("2019-03-27", "03272019.NASDAQ_ITCH50.gz", 5510131732),
    ("2019-07-30", "07302019.NASDAQ_ITCH50.gz", 3662140094),
    ("2019-08-30", "08302019.NASDAQ_ITCH50.gz", 4075649457),
    ("2019-10-18", "S101819-v50.txt.gz", 3951201663),
    ("2019-10-30", "10302019.NASDAQ_ITCH50.gz", 3872931242),
    ("2019-12-30", "12302019.NASDAQ_ITCH50.gz", 3524013057),
    ("2020-01-30", "01302020.NASDAQ_ITCH50.gz", 5597158940),
    ("2021-07-13", "S071321-v50.txt.gz", 5996745270),
    ("2021-08-13", "S081321-v50.txt.gz", 4889328604),
    ("2025-11-28", "S112825-v50.txt.gz", 4735308661),
    ("2025-12-08", "S120825-v50.txt.gz", 8775891119),
    ("2025-12-09", "S120925-v50.txt.gz", 7929915419),
    ("2025-12-10", "S121025-v50.txt.gz", 11557662295),
    ("2025-12-11", "S121125-v50.txt.gz", 10471034001),
    ("2025-12-12", "S121225-v50.txt.gz", 12551644054),
    ("2025-12-16", "S121625-v50.txt.gz", 11686489681),
    ("2025-12-17", "S121725-v50.txt.gz", 12769140400),
    ("2025-12-18", "S121825-v50.txt.gz", 11852421185),
    ("2026-05-15", "itch50_05_15.gz", 13047496628),
]
BENCH_RUNS = 3


def log(day: str, msg: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {day}: {msg}", flush=True)


class Killed(RuntimeError):
    """The tool was stopped by a signal, e.g. out of memory."""


def run(cmd: list[str], day: str, checks_may_fail: bool = True) -> tuple[float, int]:
    """Run a tool; return (seconds, exit code).

    Exit 1 means the tool ran and one of its checks failed: its JSON is
    written and the failure is recorded, never retried away. Exit 2 is a
    usage or input error, and a negative code a signal; both stop the day.
    """
    t0 = time.time()
    p = subprocess.run(cmd, capture_output=True, text=True)
    if p.returncode < 0:
        raise Killed(f"{Path(cmd[0]).name} stopped by signal {-p.returncode}")
    if p.returncode == 2 or (p.returncode == 1 and not checks_may_fail):
        raise RuntimeError(f"{Path(cmd[0]).name} exited {p.returncode}: {p.stderr[-2000:]}")
    if p.returncode == 1:
        log(day, f"{Path(cmd[0]).name}: a check failed (exit 1), recorded")
    return time.time() - t0, p.returncode


def remote_size(name: str) -> int:
    req = urllib.request.Request(BASE + name, method="HEAD")
    for attempt in range(5):  # the server is sometimes slow to answer
        try:
            with urllib.request.urlopen(req, timeout=120) as r:
                return int(r.headers["Content-Length"])
        except OSError:
            if attempt == 4:
                raise
            time.sleep(30)
    raise AssertionError("unreachable: the last attempt returns or raises")


def download(name: str, size: int, tmp: Path, day: str) -> Path:
    local = ROOT / "data" / "itch" / name   # the day of steps 0-6, kept
    if local.exists() and local.stat().st_size == size:
        return local
    path = tmp / name
    listed = remote_size(name)
    if listed != size:
        raise RuntimeError(f"{name}: server lists {listed} bytes, D-023 recorded {size}")
    if not (path.exists() and path.stat().st_size == size):
        log(day, f"downloading {size / 1e9:.1f} GB")
        # -C - resumes a partial file.
        subprocess.run(["curl", "-sS", "--fail", "--retry", "5", "--retry-all-errors", "-C", "-", "-o", str(path), BASE + name], check=True)
    if path.stat().st_size != size:
        raise RuntimeError(f"{name}: {path.stat().st_size} bytes on disk, expected {size}")
    return path


def process(date: str, name: str, size: int, tmp: Path) -> None:
    out = OUT / date
    if (out / "summary.json").exists():
        log(date, "done before, skipped")
        return
    out.mkdir(parents=True, exist_ok=True)
    tmp.mkdir(parents=True, exist_ok=True)
    path = download(name, size, tmp, date)
    t, codes = {}, {}
    # A file that fails the structural checks is not used (D-023).
    t["stats"], codes["stats"] = run([str(BIN / "itch_stats"), str(path), "--json", str(out / "stats.json")],
                                     date, checks_may_fail=False)
    log(date, f"stats {t['stats']:.0f} s")
    t["replay"], codes["replay"] = run([str(BIN / "itch_replay"), str(path), "--json", str(out / "replay.json")], date)
    log(date, f"replay {t['replay']:.0f} s")
    try:
        t["audit"], codes["audit"] = run([str(BIN / "itch_audit"), str(path), "--json", str(out / "audit.json")], date)
        shadow = True
    except Killed as err:
        # Both books may not fit in memory on a large day (D-023). Only a
        # killed run falls back: a failed comparison is a result.
        log(date, f"audit with the shadow book: {err}; running --no-shadow")
        t["audit"], codes["audit"] = run([str(BIN / "itch_audit"), str(path), "--no-shadow",
                                          "--json", str(out / "audit.json")], date)
        shadow = False
    log(date, f"audit {t['audit']:.0f} s")
    for r in range(1, BENCH_RUNS + 1):
        for book in ("opt", "map"):
            _, codes[f"bench_{book}_r{r}"] = run([str(BIN / "itch_bench"), str(path), "--book", book,
                                                  "--json", str(out / f"bench_{book}_r{r}.json")], date)
        log(date, f"bench round {r} of {BENCH_RUNS}")
    s = summarize(out, name, size, shadow, t)
    s["exit_codes"] = codes
    (out / "summary.json").write_text(json.dumps(s, indent=2))
    if path.parent == tmp:
        path.unlink()
        log(date, "done, file deleted")
    else:
        log(date, "done")


def summarize(out: Path, name: str, size: int, shadow: bool, timing: dict) -> dict:
    stats = json.loads((out / "stats.json").read_text())
    replay = json.loads((out / "replay.json").read_text())
    audit = json.loads((out / "audit.json").read_text())
    bench = {b: [json.loads((out / f"bench_{b}_r{r}.json").read_text()) for r in range(1, BENCH_RUNS + 1)]
             for b in ("opt", "map")}
    mh = audit["executions"]["market hours"]
    total = {k: sum(s[k] for s in audit["executions"].values()) for k in ("first_at_best", "behind_at_best", "below_best")}
    med = {b: statistics.median(x["book_seconds"] for x in runs) for b, runs in bench.items()}
    return {
        "file": name, "compressed_bytes": size,
        "messages": stats["messages"], "book_messages": stats["book_messages"],
        "instruments": stats["instruments"], "system_events": stats["system_events"],
        "replay_consistent": replay["consistent"], "books": replay["books"],
        "peak_live_orders": replay["peak_live_orders"], "checkpoint_mismatches": replay["checkpoint_mismatches"],
        "books_not_empty": replay["books_not_empty"],
        "audit_shadow": shadow, "books_compared": audit.get("books_compared", 0),
        "books_different": audit.get("books_different", 0),
        "market_hours": {**{k: mh[k] for k in ("first_at_best", "behind_at_best", "below_best")},
                         "first_pct": 100 * mh["first_at_best"] / max(1, sum(mh[k] for k in ("first_at_best", "behind_at_best", "below_best")))},
        "all_sessions": total,
        "touch_market_hours": audit["touch"]["market hours"],
        "bench": {b: {"median_seconds": med[b], "runs": [x["book_seconds"] for x in runs],
                      "consistent": all(x["consistent"] for x in runs),
                      "peak_rss_bytes": max(x["peak_rss_bytes"] for x in runs)} for b, runs in bench.items()},
        "speedup": med["map"] / med["opt"],
        "tool_seconds": timing,
    }


def summary() -> None:
    rows = []
    for date, _name, _size in DAYS:
        f = OUT / date / "summary.json"
        if f.exists():
            rows.append((date, json.loads(f.read_text())))
    print(f"{'day':10} {'messages':>12} {'instr':>6} {'peak':>9} {'ok':>3} {'first%':>8} {'below':>5} "
          f"{'diff':>4} {'opt s':>7} {'map s':>7} {'x':>5}")
    for date, s in rows:
        print(f"{date:10} {s['book_messages']:>12,} {s['books']:>6} {s['peak_live_orders']:>9,} "
              f"{'y' if s['replay_consistent'] else 'N':>3} {s['market_hours']['first_pct']:>8.3f} "
              f"{s['all_sessions']['below_best']:>5} {s['books_different']:>4} "
              f"{s['bench']['opt']['median_seconds']:>7.1f} {s['bench']['map']['median_seconds']:>7.1f} {s['speedup']:>5.2f}")
    print(f"{len(rows)} of {len(DAYS)} days")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--tmp", type=Path, help="download directory, outside the repository")
    ap.add_argument("--days", nargs="*", help="MMDDYYYY or YYYY-MM-DD; default: all")
    ap.add_argument("--summary", action="store_true")
    a = ap.parse_args()
    if a.summary:
        summary()
        return
    if a.tmp is None or ROOT in a.tmp.resolve().parents:
        raise SystemExit("--tmp must be a directory outside the repository")
    todo = DAYS if not a.days else [d for d in DAYS if d[0] in a.days or d[1][:8] in a.days]
    for date, name, size in todo:
        try:
            process(date, name, size, a.tmp)
        except Exception as err:  # keep going; the day is retried on the next run
            log(date, f"FAILED: {err}")
            # A failed day's download is removed too, or the next day's file
            # may not fit on the disk.
            for p in a.tmp.glob(name):
                p.unlink()
                log(date, "file deleted")


if __name__ == "__main__":
    main()
