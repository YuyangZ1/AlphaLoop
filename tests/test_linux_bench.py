"""scripts/linux_bench.py: the summary of a Linux benchmark run."""

import json

import pytest

from scripts import linux_bench

ENGINE = """\
workload: realistic, seed 42, untimed setup 210000, timed ops 2000000 (submit 52.9%, cancel 47.1%), runs 5
clock: steady_clock, back-to-back read gap median 20 ns, smallest non-zero 10 ns
MapOrderBook      {map:.2f} Mops/s | all p50    84 p99    958 p99.9    1375 max    54333 ns | submit p50   125 p99   1083 | cancel p50    42 p99    250 | checksum {c}
OrderBook        17.13 Mops/s | all p50    42 p99    375 p99.9     459 max     7000 ns | submit p50    42 p99    375 | cancel p50    41 p99     84 | checksum {c}
OrderBook+buf    {buf:.2f} Mops/s | all p50    42 p99    125 p99.9     208 max      541 ns | submit p50    42 p99    166 | cancel p50    41 p99     84 | checksum {c}
"""

MACHINE = "Architecture:  x86_64\nModel name:    AMD EPYC 7763 64-Core Processor\n"


def itch_run(book: str, seconds: float, events: int = 363118215, consistent: bool = True, latency: bool = False):
    r = {"book": book, "window_levels": 1024, "latency_run": latency, "events": events,
         "book_seconds": seconds, "m_events_per_s": events / seconds / 1e6, "window_moves": 718131,
         "wall_seconds": seconds + 20, "peak_rss_bytes": 720_000_000, "consistent": consistent}
    if latency:
        r["latency_ns"] = {"add": {"p50": 30, "p90": 60, "p99": 200, "p999": 600, "p9999": 2000, "max": 9000}}
    return r


@pytest.fixture
def results(tmp_path):
    (tmp_path / "machine.txt").write_text(MACHINE)
    for n, (m, b) in enumerate([(11.0, 44.0), (12.6, 50.0), (11.5, 46.0)], 1):
        (tmp_path / f"engine_r{n}.txt").write_text(ENGINE.format(map=m, buf=b, c=25677870))
    for n, (o, m) in enumerate([(30.0, 150.0), (36.0, 140.0), (31.0, 141.0)], 1):
        (tmp_path / f"itch_opt_r{n}.json").write_text(json.dumps(itch_run("OrderBook", o)))
        (tmp_path / f"itch_map_r{n}.json").write_text(json.dumps(itch_run("MapOrderBook", m)))
    (tmp_path / "itch_opt_latency.json").write_text(json.dumps(itch_run("OrderBook", 36.0, latency=True)))
    return tmp_path


def test_summary_takes_medians_and_the_ratio_of_medians(results):
    s, problems = linux_bench.summarize(results)
    assert problems == []
    assert s["cpu"] == "AMD EPYC 7763 64-Core Processor"
    assert s["engine_rounds"] == 3 and s["itch_rounds"] == 3
    assert s["engine"]["map"]["mops_median"] == 11.5
    assert s["engine"]["opt-buf"]["mops_runs"] == [44.0, 50.0, 46.0]
    assert s["engine_speedup"] == pytest.approx(46.0 / 11.5)
    assert s["engine_checksum"] == 25677870
    assert s["itch"]["opt"]["median_seconds"] == 31.0
    assert s["itch"]["map"]["median_seconds"] == 141.0
    assert s["itch_speedup"] == pytest.approx(141.0 / 31.0)
    assert s["itch"]["opt"]["latency_ns"]["add"]["p99"] == 200
    assert "latency_ns" not in s["itch"]["map"]
    md = linux_bench.markdown(s, problems)
    assert "**4.55×**" in md and "all runs consistent" in md


def test_inconsistent_run_is_a_problem(results):
    (results / "itch_map_r2.json").write_text(json.dumps(itch_run("MapOrderBook", 140.0, consistent=False)))
    _, problems = linux_bench.summarize(results)
    assert problems == ["itch_bench map: a run was not consistent"]


def test_inconsistent_latency_run_is_a_problem(results):
    (results / "itch_opt_latency.json").write_text(
        json.dumps(itch_run("OrderBook", 36.0, consistent=False, latency=True)))
    _, problems = linux_bench.summarize(results)
    assert problems == ["itch_bench opt: a run was not consistent"]


def test_different_message_counts_are_a_problem(results):
    (results / "itch_opt_r3.json").write_text(json.dumps(itch_run("OrderBook", 31.0, events=1)))
    _, problems = linux_bench.summarize(results)
    assert "itch_bench opt: runs applied different message counts" in problems


def test_wrong_day_size_is_a_problem(results):
    _, problems = linux_bench.summarize(results, expect_events=363118215)
    assert problems == []
    _, problems = linux_bench.summarize(results, expect_events=5)
    assert problems == ["itch_bench opt: 363,118,215 book messages, expected 5",
                        "itch_bench map: 363,118,215 book messages, expected 5"]


def test_a_missing_book_is_a_problem(results):
    for f in results.glob("itch_map_*.json"):
        f.unlink()
    _, problems = linux_bench.summarize(results)
    assert problems == ["itch_bench: results for opt only; both books are needed"]


def test_unequal_rounds_are_a_problem(results):
    (results / "itch_map_r3.json").unlink()
    _, problems = linux_bench.summarize(results)
    assert problems == ["itch_bench: the two books ran a different number of rounds"]


def test_a_missing_implementation_is_a_problem(results):
    (results / "engine_r2.txt").write_text("\n".join(
        line for line in ENGINE.format(map=12.0, buf=48.0, c=25677870).splitlines()
        if not line.startswith("OrderBook ")))
    for n in (1, 3):
        (results / f"engine_r{n}.txt").write_text((results / "engine_r2.txt").read_text())
    _, problems = linux_bench.summarize(results)
    assert problems == ["engine_bench: results for map, opt-buf only"]


def test_checksum_disagreement_is_a_problem(results):
    (results / "engine_r2.txt").write_text(ENGINE.format(map=12.0, buf=48.0, c=1))
    s, problems = linux_bench.summarize(results)
    assert s["engine_checksum"] is None
    assert problems == ["engine_bench checksums differ: [1, 25677870]"]


def test_parser_reads_real_engine_bench_output():
    line = ("OrderBook+buf    29.89 Mops/s | all p50    42 p99    125 p99.9     208 max      541 ns | "
            "submit p50    42 p99    166 | cancel p50    41 p99     84 | checksum 2563559")
    assert linux_bench.parse_engine(line) == {
        "opt-buf": {"mops": 29.89, "p50": 42, "p99": 125, "p999": 208, "checksum": 2563559}}


def test_main_exits_1_and_writes_json_on_a_problem(results, tmp_path, capsys, monkeypatch):
    (results / "itch_opt_r1.json").write_text(json.dumps(itch_run("OrderBook", 30.0, consistent=False)))
    out = tmp_path / "summary.json"
    monkeypatch.setattr("sys.argv", ["linux_bench", str(results), "--json", str(out)])
    assert linux_bench.main() == 1
    assert "FAILED" in capsys.readouterr().out
    assert json.loads(out.read_text())["problems"] == ["itch_bench opt: a run was not consistent"]
