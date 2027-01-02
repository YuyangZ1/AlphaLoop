"""
The showcase site's data files (scripts/export_site_data.py).

The committed JSON must match the records it is generated from, and hold
derived results only. Backtest reports stay local; their checks run where the
research data is.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from scripts import export_site_data as ex

ROOT = Path(__file__).resolve().parent.parent
SITE_DATA = ROOT / "site" / "data"


def _report(name):
    """A backtest report from reports/, which is local: skipped where absent, as in CI."""
    path = ROOT / "reports" / name
    if not path.exists():
        pytest.skip(f"{name} is built from local research data")
    return json.loads(path.read_text())


@pytest.fixture
def strategy_payload():
    return _report("strategy.json")


def test_committed_strategy_data_passes_the_content_check(strategy_payload):
    ex.check_strategy_payload(strategy_payload)


@pytest.mark.parametrize(
    "mutate",
    [
        pytest.param(lambda p: p.update(prices={"AAPL": [190.1]}), id="extra top-level key"),
        pytest.param(lambda p: p["periods"][0]["series"].update(close=[1.0] * len(p["periods"][0]["series"]["dates"])), id="extra series"),
        pytest.param(lambda p: p["holdings"][0].update(price=190.1), id="extra holding field"),
        pytest.param(lambda p: p["periods"][0]["metrics"]["strategy"].update(last_price=1.0), id="extra metric"),
    ],
)
def test_content_check_rejects_fields_not_on_the_allow_list(strategy_payload, mutate):
    bad = copy.deepcopy(strategy_payload)
    mutate(bad)
    with pytest.raises(ValueError, match="unexpected keys"):
        ex.check_strategy_payload(bad)


def test_content_check_rejects_a_price_series_in_place_of_nav(strategy_payload):
    bad = copy.deepcopy(strategy_payload)
    n = len(bad["periods"][0]["series"]["dates"])
    bad["periods"][0]["series"]["strategy"] = [190.0 + i for i in range(n)]
    with pytest.raises(ValueError, match="does not start near 1"):
        ex.check_strategy_payload(bad)


def test_content_check_rejects_values_that_are_not_drawdowns(strategy_payload):
    bad = copy.deepcopy(strategy_payload)
    bad["periods"][1]["series"]["strategy_dd"][5] = 0.3
    with pytest.raises(ValueError, match="not a drawdown"):
        ex.check_strategy_payload(bad)


def test_content_check_rejects_weights_that_are_not_portfolio_weights(strategy_payload):
    bad = copy.deepcopy(strategy_payload)
    first = next(iter(bad["holdings"][0]["weights"]))
    bad["holdings"][0]["weights"][first] = 187.5  # a price, not a weight
    with pytest.raises(ValueError, match="not portfolio weights"):
        ex.check_strategy_payload(bad)


def test_content_check_rejects_misaligned_series(strategy_payload):
    bad = copy.deepcopy(strategy_payload)
    bad["periods"][0]["series"]["benchmark"].pop()
    with pytest.raises(ValueError, match="expected"):
        ex.check_strategy_payload(bad)


def test_strategy_data_matches_the_frozen_results(strategy_payload):
    oos = next(p for p in strategy_payload["periods"] if p["id"] == "oos")["metrics"]
    assert round(oos["strategy"]["ann_return"], 3) == 0.343
    assert round(oos["strategy"]["sharpe"], 2) == 1.82
    assert round(oos["benchmark"]["ann_return"], 3) == 0.177


def test_research_data_matches_the_frozen_parameters():
    """The site shows the parameters the paper trading uses."""
    research = json.loads((SITE_DATA / "research.json").read_text())
    frozen = json.loads((ROOT / "data" / "strategy" / "params_oos.json").read_text())
    assert set(research) == {"params", "split", "exposure", "live_match"}
    for k in ("lookback_months", "skip_months", "vol_filter_months", "top_pct", "max_weight"):
        assert research["params"][k] == frozen[k]
    assert research["split"]["is_end"] < research["split"]["oos_start"]


def test_research_exposure_matches_the_attribution_report(attribution_payload):
    x = json.loads((SITE_DATA / "research.json").read_text())["exposure"]

    def full(models):
        return next(m for m in models if m["id"] == "ff5_mom")

    pooled = full(attribution_payload["pooled"])
    assert (x["days"], x["r2"]) == (pooled["n_days"], round(pooled["r2"], 2))
    assert (x["loading"], x["t"]) == (round(pooled["loadings"]["MOM"]["beta"], 2), round(pooled["loadings"]["MOM"]["t"], 1))
    for shown, w in zip(x["windows"], attribution_payload["windows"], strict=True):
        mom = full(w["models"])["loadings"]["MOM"]
        assert (shown["start"], shown["end"]) == (w["start"], w["end"])
        assert (shown["loading"], shown["t"]) == (round(mom["beta"], 2), round(mom["t"], 1))


def test_benchmark_values_parse_from_the_record():
    assert ex._number("47.41") == 47.41
    assert ex._number("**47.41**") == 47.41
    assert ex._number("47.43 · 47.68") == 47.55
    assert ex._number("83–84 ns") == 84.0
    assert ex._number("**125 ns**") == 125.0


def test_engine_data_matches_the_benchmark_record():
    """CI regenerates engine.json from docs/cpp/BENCHMARKS.md; the committed copy must match."""
    committed = json.loads((SITE_DATA / "engine.json").read_text())
    assert ex.build_engine() == committed


def test_engine_steps_and_headline_numbers():
    engine = ex.build_engine()
    assert [s["id"] for s in engine["steps"]] == ["baseline", "o1", "o2", "o3", "o4"]
    mops = [s["mops"] for s in engine["steps"]]
    assert mops == sorted(mops), "each step should be at least as fast as the one before"
    assert engine["final"]["mops"] == 47.41
    assert engine["final"]["p999"] == 125.0
    assert engine["final"]["baseline_p999"] == 792.0


def test_itch_data_matches_the_records():
    """CI regenerates itch.json from BENCHMARKS.md; the committed copy must match."""
    committed = json.loads((SITE_DATA / "itch.json").read_text())
    assert ex.build_itch() == committed


def test_itch_headline_numbers():
    itch = ex.build_itch()
    assert itch["messages"] == 363_118_215
    assert itch["instruments"] == 8_695
    assert itch["default_window"] == 1_024
    opt = next(b for b in itch["books"] if b["window"] == itch["default_window"])
    base = next(b for b in itch["books"] if b["book"] == "MapOrderBook")
    assert (opt["seconds"], base["seconds"]) == (31.17, 142.91)
    assert [b["window"] for b in itch["books"]] == [256, 1_024, 4_096, 16_384, None]
    market = next(q for q in itch["queue"] if q["session"] == "Market hours")
    assert (market["executions"], market["first_pct"], market["below"]) == (7_998_757, 99.912, 0)
    assert itch["checks"] == {"checkpoints": 21, "comparisons": 120_364, "differences": 0}
    add = next(r for r in itch["latency"]["rows"] if r["message"] == "Add")
    assert itch["latency"]["columns"] == ["OrderBook 1,024", "OrderBook 4,096", "MapOrderBook"]
    assert add["values"][0] == [42, 292, 750, 3_125]


@pytest.mark.parametrize(
    "mutate",
    [
        pytest.param(lambda p: p.update(symbols=["AAPL"]), id="extra top-level key"),
        pytest.param(lambda p: p["books"][0].update(symbol="AAPL"), id="extra book field"),
        pytest.param(lambda p: p["queue"][0].update(orders=[1, 2]), id="extra queue field"),
        pytest.param(lambda p: p["latency"]["rows"][0].update(samples=[42]), id="extra latency field"),
        pytest.param(lambda p: p["days"][0].update(symbols=["AAPL"]), id="extra day field"),
    ],
)
def test_itch_content_check_rejects_fields_not_on_the_allow_list(mutate):
    bad = ex.build_itch()
    mutate(bad)
    with pytest.raises(ValueError, match="unexpected keys"):
        ex.check_itch_payload(bad)


def test_itch_days_match_the_twenty_day_run():
    days = ex.build_itch()["days"]
    assert len(days) == 20
    assert [d["day"] for d in days] == sorted(d["day"] for d in days)
    assert sum(d["messages"] for d in days) == 11_079_320_637
    assert sum(d["comparisons"] for d in days) == 3_300_266
    assert all(d["differences"] == 0 for d in days)
    assert min(d["speedup"] for d in days) == 3.81
    assert max(d["speedup"] for d in days) == 5.00
    assert days[0] == {"day": "2019-01-30", "messages": 363_118_215, "books": 8_695, "peak_orders": 1_742_866,
                       "first_pct": 99.912, "comparisons": 120_364, "differences": 0, "speedup": 4.37}


def test_itch_cores_match_the_several_cores_run():
    cores = ex.build_itch()["cores"]
    assert cores["verified_instruments"] == 8_695
    assert cores["books_alone"] == [
        {"threads": 1, "seconds": 32.14, "speedup": 1.0},
        {"threads": 2, "seconds": 17.2, "speedup": 1.87},
        {"threads": 4, "seconds": 9.81, "speedup": 3.28},
        {"threads": 8, "seconds": 6.94, "speedup": 4.63},
    ]


def test_itch_content_check_rejects_extra_fields_in_cores():
    bad = ex.build_itch()
    bad["cores"]["books_alone"][0]["shard_events"] = [1, 2]
    with pytest.raises(ValueError, match="unexpected keys"):
        ex.check_itch_payload(bad)


def test_itch_content_check_rejects_a_day_share_out_of_range():
    bad = ex.build_itch()
    bad["days"][3]["first_pct"] = 101.0
    with pytest.raises(ValueError, match="percentage"):
        ex.check_itch_payload(bad)


def test_itch_content_check_rejects_a_default_window_without_timing():
    bad = ex.build_itch()
    bad["default_window"] = 2_048
    with pytest.raises(ValueError, match="default window"):
        ex.check_itch_payload(bad)


def test_engineering_scores_match_the_testing_records():
    committed = json.loads((SITE_DATA / "engineering.json").read_text())
    assert committed["mutation"]["python"] == ex._mutation_score(ex.TESTING_MD, ex.PY_MUTATION_RUN)
    assert committed["mutation"]["cpp"] == ex._mutation_score(ex.TESTING_MD, ex.CPP_MUTATION_RUN)
    assert committed["mutation"]["python"] == [13, 13]
    assert committed["mutation"]["cpp"] == [14, 14]
    assert committed["mutation"]["total"] == ex._mutation_total(ex.TESTING_MD) == [138, 138]


# --- sweep.json (scripts/sweep_backtest.py) ---------------------------------

@pytest.fixture
def sweep_payload():
    return json.loads((SITE_DATA / "sweep.json").read_text())


def test_committed_sweep_data_passes_the_content_check(sweep_payload):
    from scripts.sweep_backtest import check_sweep_payload

    check_sweep_payload(sweep_payload)
    assert sweep_payload["parity"]["pick_mismatches"] == 0
    # The headline pair is the ablation's reference and production rows.
    rows = {v["key"]: v for v in sweep_payload["ablation"]["variants"]}
    assert sweep_payload["speed"]["python_ms_per_set"] == round(rows["A"]["ms_per_set"], 2)
    assert sweep_payload["speed"]["kernel_ms_per_set"] == round(rows["cpp-prefix-me"]["ms_per_set"], 3)
    assert sweep_payload["window"]["end"] <= json.loads((SITE_DATA / "research.json").read_text())["split"]["is_end"]


@pytest.mark.parametrize(
    "mutate, match",
    [
        pytest.param(lambda p: p.update(prices=[190.1]), "unexpected keys", id="extra top-level key"),
        pytest.param(lambda p: p["cells"][0][0].update(close=190.1), "unexpected keys", id="extra cell field"),
        pytest.param(lambda p: p["frozen"].update(ticker="AAPL"), "unexpected keys", id="extra frozen field"),
        pytest.param(lambda p: p["cells"][0].pop(), "do not match the axes", id="short row"),
        pytest.param(lambda p: p.pop("parity"), "parity must have", id="no parity"),
        pytest.param(lambda p: p["speed"].pop("machine"), "speed must have", id="incomplete speed"),
        pytest.param(lambda p: p["chosen"].update(top_pct=0.33), "not on the grid", id="chosen off the grid"),
        pytest.param(lambda p: p["cells"][1][1].update(sharpe="high"), "not a number", id="non-numeric metric"),
        pytest.param(lambda p: p.pop("ablation"), "ablation is missing", id="no ablation"),
        pytest.param(lambda p: p["ablation"].update(prices=[1.0]), "unexpected keys", id="extra ablation key"),
        pytest.param(lambda p: p["ablation"]["variants"].pop(), "variants must be exactly", id="missing variant"),
        pytest.param(lambda p: p["ablation"]["variants"][0].update(close=190.1), "unexpected keys",
                     id="extra variant field"),
        pytest.param(lambda p: p["ablation"]["variants"][2]["stage_ms"].update(signal=-1), "positive time",
                     id="negative time"),
        pytest.param(lambda p: p["ablation"]["variants"][2].update(ms_per_set="fast"), "positive time",
                     id="non-numeric time"),
        pytest.param(lambda p: p["ablation"]["scaling"]["signal_ms"]["cpp-prefix"].pop(), "does not match",
                     id="short scaling series"),
        pytest.param(lambda p: p["ablation"]["scaling"]["panel"].update(tickers=["AAPL"]), "unexpected keys",
                     id="extra scaling panel field"),
    ],
)
def test_sweep_content_check_rejects_bad_payloads(sweep_payload, mutate, match):
    from scripts.sweep_backtest import check_sweep_payload

    bad = copy.deepcopy(sweep_payload)
    mutate(bad)
    with pytest.raises(ValueError, match=match):
        check_sweep_payload(bad)


# --- attribution.json (scripts/attribution.py) --------------------------------

@pytest.fixture
def attribution_payload():
    return _report("attribution.json")


def test_committed_attribution_data_passes_the_content_check(attribution_payload):
    from scripts.attribution import check_attribution_payload

    check_attribution_payload(attribution_payload)


def test_attribution_matches_the_strategy_data(attribution_payload, strategy_payload):
    """Same days, and the same total return, as the strategy section shows.

    The factor data is published with a lag, so a recent window's attribution
    may cover only the first part of its days.
    """
    periods = {p["id"]: p for p in strategy_payload["periods"]}
    assert [w["id"] for w in attribution_payload["windows"]] == ["is", "oos", "oos2"]
    for w in attribution_payload["windows"]:
        p = periods[w["id"]]
        n = len(w["dates"])
        assert w["dates"] == p["series"]["dates"][:n]
        if w["id"] != "oos2":
            assert n == len(p["series"]["dates"])
        nav = p["series"]["strategy"]
        assert w["vs_spy"]["total_return"] == pytest.approx(nav[n - 1] / nav[0] - 1, abs=1e-4)
        assert w["vs_spy"]["n_days"] == n - 1


def test_in_sample_variants_rebuild_the_strategy(attribution_payload):
    """The variant test ran on in-sample data, and its 'strategy' row is the frozen backtest."""
    variants = {v["id"]: v for v in attribution_payload["is_variants"]}
    assert set(variants) == {"strategy", "return_only", "low_vol_only"}
    is_window = next(w for w in attribution_payload["windows"] if w["id"] == "is")
    full = next(m for m in is_window["models"] if m["id"] == "ff5_mom")
    assert variants["strategy"]["model"] == full
    assert variants["strategy"]["total_return"] == pytest.approx(is_window["vs_spy"]["total_return"], abs=1e-6)


@pytest.mark.parametrize(
    "mutate, match",
    [
        pytest.param(lambda p: p.update(spy_close=[590.1]), "unexpected keys", id="extra top-level key"),
        pytest.param(lambda p: p["is_variants"][0].update(holdings=["AAPL"]), "unexpected keys", id="extra variant field"),
        pytest.param(lambda p: p["windows"][0].update(factor_returns=[0.01]), "unexpected keys", id="extra window field"),
        pytest.param(lambda p: p["windows"][0]["vs_spy"].pop("beta"), "missing keys", id="missing figure"),
        pytest.param(lambda p: p["windows"][0].update(spy_nav=[590.1] * len(p["windows"][0]["dates"])), "growth-of-1", id="prices in place of growth"),
        pytest.param(lambda p: p["windows"][0]["spy_nav"].pop(), "differ in length", id="short series"),
        pytest.param(lambda p: p["windows"][1]["models"][2]["contributions"].update(MOM=0.5), "do not sum", id="decomposition off"),
        pytest.param(lambda p: p["windows"][1]["models"][0].update(r2=1.2), "outside", id="R2 out of range"),
        pytest.param(lambda p: p["pooled"][0].update(alpha_t=float("nan")), "finite", id="NaN"),
        pytest.param(lambda p: p["models"][0]["factors"].append("XYZ"), "unknown factors", id="unknown factor"),
    ],
)
def test_attribution_content_check_rejects_bad_payloads(attribution_payload, mutate, match):
    from scripts.attribution import check_attribution_payload

    bad = copy.deepcopy(attribution_payload)
    mutate(bad)
    with pytest.raises(ValueError, match=match):
        check_attribution_payload(bad)


# --------------------------------------------------------------------------
# robustness.json
# --------------------------------------------------------------------------

@pytest.fixture
def robustness_payload():
    return _report("robustness.json")


def test_committed_robustness_data_passes_the_content_check(robustness_payload):
    ex.check_robustness_payload(robustness_payload)


def test_robustness_matches_the_strategy_data(robustness_payload, strategy_payload):
    sharpe = {p["id"]: p["metrics"]["strategy"]["sharpe"] for p in strategy_payload["periods"]}
    total = {p["id"]: p["metrics"]["strategy"]["total_return"] for p in strategy_payload["periods"]}
    c = robustness_payload["costs"]
    at = c["bps"].index(c["assumed_bps"])
    for w in robustness_payload["windows"]:
        if w["id"] in sharpe:
            assert w["sharpe"] == pytest.approx(sharpe[w["id"]], abs=1e-4)
            assert c["total_return"][w["id"]][at] == pytest.approx(total[w["id"]], abs=1e-5)
    assert robustness_payload["deflated"]["sharpe"] == pytest.approx(sharpe["is"], abs=1e-4)


@pytest.mark.parametrize(
    "mutate, match",
    [
        (lambda p: p.update(returns=[0.01]), "top level"),
        (lambda p: p["windows"][0].update(nav=[1.0]), "window"),
        (lambda p: p["windows"][0].update(ci=[2.0, 3.0]), "inconsistent"),
        (lambda p: p["windows"].reverse(), "order"),
        (lambda p: p["deflated"].update(dsr=1.5), "DSR"),
        (lambda p: p["costs"].update(assumed_bps=7), "assumed"),
        (lambda p: p["costs"]["total_return"]["oos"].reverse(), "fall"),
        (lambda p: p["costs"]["breakeven_bps"].pop("oos"), "every window"),
        (lambda p: p["momentum"].update(daily=[0.0]), "momentum"),
    ],
)
def test_robustness_content_check_rejects_bad_payloads(robustness_payload, mutate, match):
    p = copy.deepcopy(robustness_payload)
    mutate(p)
    with pytest.raises(ValueError, match=match):
        ex.check_robustness_payload(p)
