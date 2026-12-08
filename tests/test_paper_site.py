"""
Site data for the paper-trading section (scripts/paper_site.py).

paper.json is built in CI from the paper-ledger branch and published, so
the checks here are about content: returns since the start, counts and
names only, consistent with the ledger they come from.
"""

from __future__ import annotations

import copy
import json

import pytest

from paper_trading.ledger import Ledger
from scripts import paper_site as ps


def _record(date, session, tickers, orders, equity=100_000.0, mode="executed", fills=None):
    return {
        "rebalance_date": date, "session": session, "run_at": f"{session}T22:30:00+00:00", "mode": mode,
        "params": {}, "data": {}, "unpriced": [],
        "targets": [{"ticker": t, "weight": 1 / len(tickers), "signal": 1.0} for t in tickers],
        "account_before": {"equity": equity, "cash": 0.0, "positions": 0},
        "orders": orders, "fills": fills,
    }


def _order(oid, ticker, side, delta):
    return {"ticker": ticker, "side": side, "target_weight": 0.5, "delta_dollars": delta,
            "last_price": 10.0, "qty": None, "notional": abs(delta), "status": "submitted",
            "order_id": oid, "error": None}


@pytest.fixture
def ledger(tmp_path):
    lg = Ledger(tmp_path)
    lg.write_meta({"start": "2026-12-07", "as_of": "2027-01-04", "next_rebalance": "2027-01-29"})
    lg.write_rebalance(_record("2026-11-30", "2026-12-07", ["AAA", "BBB"],
                               [_order("o1", "AAA", "buy", 50_000.0), _order("o2", "BBB", "buy", 49_000.0)],
                               fills={"checked_at": "x", "orders": [
                                   {"order_id": "o1", "status": "filled"}, {"order_id": "o2", "status": "canceled"}]}))
    lg.write_rebalance(_record("2026-12-31", "2026-12-31", ["BBB", "CCC"],
                               [_order("o3", "AAA", "sell", -51_000.0), _order("o4", "CCC", "buy", 50_000.0),
                                _order(None, "DDD", "buy", 10.0)], equity=102_000.0))
    lg.write_equity([
        {"date": "2026-12-07", "equity": 100_000.0, "spy_return": None},
        {"date": "2026-12-08", "equity": 101_000.0, "spy_return": 0.01},
        {"date": "2026-12-09", "equity": 99_990.0, "spy_return": -0.02},
    ])
    return tmp_path


def test_payload_from_a_ledger(ledger):
    p = ps.build_payload(ledger)
    assert p["status"] == "running" and p["start"] == "2026-12-07"
    assert p["dates"] == ["2026-12-07", "2026-12-08", "2026-12-09"]
    assert p["strategy"] == pytest.approx([0.0, 0.01, -0.0001])
    assert p["spy"] == pytest.approx([0.0, 0.01, 1.01 * 0.98 - 1])
    assert p["summary"]["excess_return"] == pytest.approx(-0.0001 - (1.01 * 0.98 - 1))

    latest, first = p["rebalances"]
    assert latest["date"] == "2026-12-31" and first["date"] == "2026-11-30", "latest first"
    assert first["filled"] == 1 and first["orders"] == 2 and first["added"] == []
    assert latest["filled"] is None and latest["orders"] == 2, "an order that was never sent is not counted"
    assert latest["turnover"] == pytest.approx(101_000 / 102_000)
    assert latest["added"] == ["CCC"] and latest["removed"] == ["AAA"]
    assert p["holdings"] == {"date": "2026-12-31", "tickers": ["BBB", "CCC"]}


def test_orders_of_an_earlier_partial_attempt_are_counted(tmp_path):
    lg = Ledger(tmp_path)
    lg.write_meta({"start": "2026-12-07", "as_of": "2026-12-08", "next_rebalance": "2026-12-31"})
    rec = _record("2026-11-30", "2026-12-07", ["AAA", "BBB"], [_order("o3", "BBB", "buy", 1_000.0)], equity=99_000.0,
                  fills={"checked_at": "x", "orders": [{"order_id": "o1", "status": "filled"},
                                                       {"order_id": "o3", "status": "filled"}]})
    rec["previous_attempts"] = [dict(_record("2026-11-30", "2026-12-04", ["AAA", "BBB"], [
        _order("o1", "AAA", "buy", 50_000.0), _order(None, "BBB", "buy", 49_000.0)]), mode="partial")]
    lg.write_rebalance(rec)
    r = ps.build_payload(tmp_path)["rebalances"][0]
    assert r["orders"] == 2 and r["filled"] == 2
    assert r["turnover"] == pytest.approx(50_000 / 100_000 + 1_000 / 99_000), "each attempt over its own equity"


def test_untradable_targets_are_not_listed_as_holdings(tmp_path):
    lg = Ledger(tmp_path)
    lg.write_meta({"start": "2026-12-07", "as_of": "2026-12-07", "next_rebalance": "2026-12-31"})
    rec = _record("2026-11-30", "2026-12-07", ["AAA", "BBB", "EEE"], [_order("o1", "AAA", "buy", 1.0)])
    rec["not_tradable"] = ["EEE"]
    lg.write_rebalance(rec)
    p = ps.build_payload(tmp_path)
    assert p["holdings"]["tickers"] == ["AAA", "BBB"] and p["rebalances"][0]["names"] == 2


def test_only_executed_rebalances_are_shown(ledger):
    Ledger(ledger).write_rebalance(_record("2027-01-29", "2027-01-29", ["EEE"], [], mode="dry-run"))
    Ledger(ledger).write_rebalance(_record("2027-02-26", "2027-02-26", ["FFF"],
                                           [_order("o9", "FFF", "buy", 5.0)], mode="partial"))
    p = ps.build_payload(ledger)
    assert [r["date"] for r in p["rebalances"]] == ["2026-12-31", "2026-11-30"]
    assert p["holdings"]["tickers"] == ["BBB", "CCC"]


def test_payload_holds_no_dollar_amounts_or_prices(ledger):
    counts = {"sessions", "names", "orders", "filled"}
    keys, numbers = set(), []

    def walk(obj, key=None):
        if isinstance(obj, dict):
            for k, v in obj.items():
                keys.add(k)
                walk(v, k)
        elif isinstance(obj, list):
            for v in obj:
                walk(v, key)
        elif isinstance(obj, (int, float)) and not isinstance(obj, bool) and key not in counts:
            numbers.append(obj)

    walk(ps.build_payload(ledger))
    assert not {k for k in keys if any(w in k for w in ("equity", "price", "notional", "delta", "cash"))}
    assert numbers and all(abs(v) < 5 for v in numbers), "returns and shares only"


@pytest.mark.parametrize("setup", ["no ledger", "dry run only"])
def test_not_started(tmp_path, setup):
    if setup == "dry run only":
        lg = Ledger(tmp_path)
        lg.write_meta({"as_of": "2026-12-07", "next_rebalance": "2026-12-31"})
        lg.write_rebalance(_record("2026-11-30", "2026-12-07", ["AAA"], [], mode="dry-run"))
        p = ps.build_payload(tmp_path)
        assert p["next_rebalance"] == "2026-12-31"
    else:
        p = ps.build_payload(None)
    assert p["status"] == "not_started" and p["rebalances"] == [] and p["dates"] == []
    ps.check_paper_payload(p)


def test_started_before_the_first_reported_day(tmp_path):
    lg = Ledger(tmp_path)
    lg.write_meta({"start": "2026-12-07", "as_of": "2026-12-07", "next_rebalance": "2026-12-31"})
    lg.write_rebalance(_record("2026-11-30", "2026-12-07", ["AAA"], [_order("o1", "AAA", "buy", 1.0)]))
    p = ps.build_payload(tmp_path)
    assert p["status"] == "running" and p["dates"] == [] and p["summary"] is None


@pytest.mark.parametrize("mutate, match", [
    (lambda p: p.update(equity=[100_000.0]), "unexpected keys"),
    (lambda p: p["rebalances"][0].update(notional=5.0), "unexpected keys"),
    (lambda p: p["summary"].pop("sessions"), "missing keys"),
    (lambda p: p.update(strategy=[0.0, 190.0, 191.0]), "not a return since the start"),
    (lambda p: p.update(spy=[0.01, 0.02, 0.03]), "must start at 0"),
    (lambda p: p["strategy"].append(0.1), "differ in length"),
    (lambda p: p["summary"].update(total_return=0.5), "differs from the series"),
    (lambda p: p["rebalances"][0].update(filled=9), "more fills than orders"),
    (lambda p: p["rebalances"][0].update(turnover=float("nan")), "finite"),
    (lambda p: p["holdings"].update(date="2026-11-30"), "not the latest rebalance"),
    (lambda p: p["holdings"]["tickers"].append("ZZZ"), "name count"),
    (lambda p: p.update(dates=p["dates"][::-1]), "increasing"),
    (lambda p: p.update(status="not_started"), "before trading has started"),
])
def test_content_check_rejects_bad_payloads(ledger, mutate, match):
    bad = copy.deepcopy(ps.build_payload(ledger))
    mutate(bad)
    with pytest.raises(ValueError, match=match):
        ps.check_paper_payload(bad)


def test_cli_writes_a_not_started_file_without_a_ledger(tmp_path, monkeypatch):
    out = tmp_path / "paper.json"
    monkeypatch.setattr("sys.argv", ["paper_site", "--ledger", str(tmp_path / "missing"), "--out", str(out)])
    ps.main()
    assert json.loads(out.read_text())["status"] == "not_started"
