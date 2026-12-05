"""
Order planning and replay. The broker is a fake: no request leaves the
process, and every submission is recorded so tests can assert exactly what
would have been sent.
"""

from __future__ import annotations

from types import SimpleNamespace

import pandas as pd
import pytest
from alpaca.trading.enums import OrderSide, OrderStatus

import db
from paper_trading.rebalance import plan_orders, replay_run, submit_orders


class FakeBroker:
    def __init__(self, orders=None):
        self.orders = orders or {}   # order_id -> (OrderStatus, filled_qty) or Exception
        self.submitted = []

    def get_order_by_id(self, order_id):
        found = self.orders[order_id]
        if isinstance(found, Exception):
            raise found
        status, filled = found
        return SimpleNamespace(status=status, filled_qty=str(filled))

    def submit_order(self, req):
        self.submitted.append(req)
        return SimpleNamespace(id=f"new-{len(self.submitted)}")


class NoBroker:
    """Fails the test if anything touches the broker."""

    def __getattr__(self, name):
        raise AssertionError(f"broker.{name} called during a dry run")


# ---- plan_orders --------------------------------------------------------------

def _account(equity, positions):
    return {"equity": equity, "cash": 0.0, "buying_power": 0.0, "positions": positions}


def test_plan_buys_sells_and_fully_exits_names_not_in_target():
    targets = pd.DataFrame({"ticker": ["AAA", "BBB", "CCC"], "weight": [0.5, 0.3, 0.2]})
    account = _account(10_000, {
        "AAA": {"qty": 50, "market_value": 5_000},   # on target: no order
        "BBB": {"qty": 80, "market_value": 4_000},   # over target: sell 1,000 / 50 = 20 shares
        "ZZZ": {"qty": 7, "market_value": 700},      # dropped from target: sell everything
    })
    prices = {"AAA": 100.0, "BBB": 50.0, "CCC": 25.0, "ZZZ": 100.0}

    orders = {o.ticker: o for o in plan_orders(targets, account, prices)}

    assert set(orders) == {"BBB", "CCC", "ZZZ"}
    assert (orders["BBB"].side, orders["BBB"].qty) == ("sell", 20.0)
    assert (orders["CCC"].side, orders["CCC"].notional) == ("buy", 2_000.0)
    assert (orders["ZZZ"].side, orders["ZZZ"].qty) == ("sell", 7.0)


def test_plan_never_sells_more_than_is_held():
    targets = pd.DataFrame({"ticker": ["AAA"], "weight": [0.1]})
    # Stale market value says 9,000 but only 10 shares are held.
    account = _account(10_000, {"AAA": {"qty": 10, "market_value": 9_000}})
    (order,) = plan_orders(targets, account, {"AAA": 100.0})
    assert order.side == "sell" and order.qty == 10.0


def test_plan_skips_tiny_trades_and_names_without_a_price():
    targets = pd.DataFrame({"ticker": ["AAA", "BBB"], "weight": [0.5, 0.5]})
    account = _account(10_000, {"AAA": {"qty": 50, "market_value": 4_999.5}})
    assert plan_orders(targets, account, {"AAA": 100.0}) == []   # $0.50 delta; BBB has no price


def test_dry_run_never_touches_the_broker():
    targets = pd.DataFrame({"ticker": ["AAA"], "weight": [1.0]})
    orders = plan_orders(targets, _account(1_000, {}), {"AAA": 10.0})
    results = submit_orders(NoBroker(), orders, dry_run=True)
    assert [r["status"] for r in results] == ["dry-run"]


# ---- replay_run ---------------------------------------------------------------

def _row(entity, status, order_id=None, side="buy"):
    return {"entity": entity, "side": side, "status": status, "order_id": order_id,
            "qty": 1.0 if side == "sell" else None,
            "notional": 100.0 if side == "buy" else None, "delta_dollars": 100.0}


@pytest.fixture
def audit(monkeypatch):
    rows = []
    monkeypatch.setattr(db, "read_audit", lambda run_id: list(rows))
    return rows


def test_replay_resubmits_only_orders_that_never_executed(audit):
    audit.extend([
        _row("DRY", "dry-run"),
        _row("DRY2", "skipped_dry_run"),                 # a dry-run row after one replay
        _row("ERR", "error"),                            # submit failed, never reached the broker
        _row("FILLED", "submitted", "o-filled"),
        _row("ACCEPTED", "submitted", "o-accepted"),
        _row("CANCELED", "submitted", "o-canceled", side="sell"),
        _row("PARTIAL", "submitted", "o-partial"),
        _row("UNKNOWN", "submitted", "o-unknown"),
    ])
    broker = FakeBroker({
        "o-filled": (OrderStatus.FILLED, 1),
        "o-accepted": (OrderStatus.ACCEPTED, 0),
        "o-canceled": (OrderStatus.CANCELED, 0),
        "o-partial": (OrderStatus.EXPIRED, 0.4),
        "o-unknown": ConnectionError("broker unreachable"),
    })

    results = {r.get("ticker") or r.get("entity"): r["status"] for r in replay_run("run-1", broker)}

    assert results == {
        "DRY": "skipped_dry_run",
        "DRY2": "skipped_dry_run",
        "ERR": "submitted",
        "FILLED": "already_done",
        "ACCEPTED": "already_done",
        "CANCELED": "submitted",
        "PARTIAL": "partial_needs_rebalance",
        "UNKNOWN": "unknown_needs_check",
    }
    sent = {(r.symbol, r.side) for r in broker.submitted}
    assert sent == {("ERR", OrderSide.BUY), ("CANCELED", OrderSide.SELL)}


def test_replaying_twice_never_turns_a_dry_run_into_an_order(audit):
    audit.append(_row("DRY", "dry-run"))
    broker = FakeBroker()
    first = replay_run("run-1", broker)
    audit[:] = [{**first[0], "entity": "DRY"}]      # what write_audit would store
    replay_run("run-1", broker)
    assert broker.submitted == []


def test_replay_of_unknown_run_is_an_error(audit):
    with pytest.raises(ValueError, match="no audit rows"):
        replay_run("missing", FakeBroker())
