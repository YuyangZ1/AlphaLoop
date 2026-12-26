"""
The paper-trading watchdog: which session is due, and what a ledger lacks.

Ledgers are written to a temporary directory; nothing leaves the process.
"""

from __future__ import annotations

import json
from datetime import datetime

import pandas as pd
import pytest

from paper_trading import watchdog
from paper_trading.ledger import Ledger


def utc(ts: str) -> datetime:
    return pd.Timestamp(ts, tz="UTC").to_pydatetime()


@pytest.mark.parametrize("now, due", [
    ("2026-12-09 14:29", "2026-12-07"),   # Wednesday, just before Tuesday is due
    ("2026-12-09 14:30", "2026-12-08"),   # Wednesday, Tuesday due
    ("2026-12-06 16:23", "2026-12-04"),   # Sunday: Friday
    ("2026-12-07 16:23", "2026-12-04"),   # Monday: still Friday
    ("2026-11-27 16:23", "2026-11-25"),   # day after Thanksgiving
    ("2026-11-28 16:23", "2026-11-27"),   # Saturday: the early-close Friday
    ("2026-12-26 16:23", "2026-12-24"),   # Christmas on a Friday
    ("2026-12-28 16:23", "2026-12-24"),   # the Monday after it
    ("2027-01-01 16:23", "2026-12-31"),   # New Year's Day: the month-end session
])
def test_due_session(now, due):
    assert watchdog.due_session(utc(now)) == pd.Timestamp(due)


def test_due_session_needs_a_timezone():
    with pytest.raises(ValueError, match="timezone"):
        watchdog.due_session(datetime(2026, 12, 9, 16, 23))


def write_ledger(root, *, as_of, equity_to=None, start="2026-12-07", rebalances=None):
    ledger = Ledger(root)
    meta = {"as_of": as_of, "next_rebalance": "2026-12-31", "last_run_utc": "x"}
    if start:
        meta["start"] = start
    ledger.write_meta(meta)
    if equity_to:
        days = pd.bdate_range(start, equity_to)
        ledger.write_equity([{"date": str(d.date()), "equity": 1e5, "spy_return": None}
                             for d in days])
    for date, mode in (rebalances or {"2026-11-30": "executed"}).items():
        ledger.rebalance_path(date).parent.mkdir(parents=True, exist_ok=True)
        ledger.rebalance_path(date).write_text(json.dumps({"rebalance_date": date, "mode": mode}))
    return ledger


NOW = utc("2026-12-16 16:23")   # Wednesday: Tuesday the 15th is due


def test_an_up_to_date_ledger_passes(tmp_path):
    ledger = write_ledger(tmp_path, as_of="2026-12-15", equity_to="2026-12-15")
    assert watchdog.check(ledger, NOW, require_executed=True) == []


def test_a_missed_session_is_reported(tmp_path):
    ledger = write_ledger(tmp_path, as_of="2026-12-14", equity_to="2026-12-14")
    problems = watchdog.check(ledger, NOW, require_executed=False)
    assert problems == ["last session recorded is 2026-12-14, expected 2026-12-15",
                        "equity recorded up to 2026-12-14, expected 2026-12-15"]


def test_equity_behind_the_session_is_reported(tmp_path):
    # The run after the close recorded the session, but no morning run added its equity.
    ledger = write_ledger(tmp_path, as_of="2026-12-15", equity_to="2026-12-14")
    assert watchdog.check(ledger, NOW, require_executed=False) == [
        "equity recorded up to 2026-12-14, expected 2026-12-15"]


def test_a_ledger_without_equity_rows_is_reported(tmp_path):
    ledger = write_ledger(tmp_path, as_of="2026-12-15")
    assert watchdog.check(ledger, NOW, require_executed=False) == [
        "equity recorded up to None, expected 2026-12-15"]


def test_equity_is_not_required_before_the_first_rebalance(tmp_path):
    ledger = write_ledger(tmp_path, as_of="2026-12-15", start=None)
    assert watchdog.check(ledger, NOW, require_executed=False) == []


def test_a_missing_ledger_is_reported(tmp_path):
    assert watchdog.check(Ledger(tmp_path), NOW, require_executed=False) == [
        "the ledger has no meta.json"]


def test_a_weekend_is_not_a_missed_run(tmp_path):
    ledger = write_ledger(tmp_path, as_of="2026-12-11", equity_to="2026-12-11")
    for now in ("2026-12-12 16:23", "2026-12-13 16:23", "2026-12-14 16:23"):
        assert watchdog.check(ledger, utc(now), require_executed=True) == []
    assert watchdog.check(ledger, utc("2026-12-15 16:23"), require_executed=False) != []


def test_christmas_is_not_a_missed_run(tmp_path):
    ledger = write_ledger(tmp_path, as_of="2026-12-24", equity_to="2026-12-24")
    for now in ("2026-12-26 16:23", "2026-12-27 16:23", "2026-12-28 16:23"):
        assert watchdog.check(ledger, utc(now), require_executed=True) == []


@pytest.mark.parametrize("rebalances, ok", [
    ({"2026-11-30": "executed", "2026-12-31": "executed"}, True),
    ({"2026-11-30": "executed", "2026-12-31": "dry_run"}, False),
    ({"2026-11-30": "executed", "2026-12-31": "partial"}, False),
    ({"2026-11-30": "executed"}, False),
])
def test_a_month_end_must_be_executed_when_orders_are_on(tmp_path, rebalances, ok):
    ledger = write_ledger(tmp_path, as_of="2026-12-31", equity_to="2026-12-31",
                          rebalances=rebalances)
    now = utc("2027-01-01 16:23")
    problems = watchdog.check(ledger, now, require_executed=True)
    assert problems == ([] if ok else ["the 2026-12-31 rebalance has not been executed"])
    # A dry-run setup records month-ends without executing them.
    assert watchdog.check(ledger, now, require_executed=False) == []


class FrozenClock:
    moment = utc("2026-12-16 16:23")

    @classmethod
    def now(cls, tz=None):
        return cls.moment


def test_main_exits_with_an_error_only_when_the_ledger_is_behind(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(watchdog, "datetime", FrozenClock)
    write_ledger(tmp_path, as_of="2026-12-15", equity_to="2026-12-15")
    assert watchdog.main(["--ledger", str(tmp_path), "--require-executed"]) == 0
    assert "up to date through 2026-12-15" in capsys.readouterr().out

    write_ledger(tmp_path, as_of="2026-12-14", equity_to="2026-12-14")
    assert watchdog.main(["--ledger", str(tmp_path)]) == 1
    assert "::error::last session recorded is 2026-12-14" in capsys.readouterr().out
