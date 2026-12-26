"""
Checks that the scheduled paper trading kept its ledger up to date.

    python -m paper_trading.watchdog --ledger ledger [--require-executed]

The workflow .github/workflows/paper-watchdog.yml runs this once a day,
apart from the trading runs. It reads only the ledger, so it needs no keys,
and it looks at what was recorded, not at whether a run was started: a run
GitHub dropped, one that did nothing because the Alpaca keys were missing,
or one that failed all leave the ledger behind. It then exits with an error,
and GitHub sends its usual failed-workflow notice to the maintainer.

The newest session the ledger must hold is the latest NYSE session whose
next calendar day reached DUE_UTC: by then that session has had its run
after the close and the two the next morning (02:17 and 13:17 UTC), the
last of which records its equity. Weekends and holidays come from the
exchange calendar, so they never count as missed.
"""

from __future__ import annotations

import argparse
import sys
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

from paper_trading import live
from paper_trading.ledger import Ledger

# A session is due once its next calendar day reaches this time (UTC): an
# hour after the 13:17 run that records its equity.
DUE_UTC = pd.Timedelta(hours=14, minutes=30)


def due_session(now: datetime) -> pd.Timestamp:
    """The newest session the ledger must have recorded at `now`."""
    ts = pd.Timestamp(now)
    if ts.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    utc = ts.tz_convert("UTC")
    today = utc.normalize().tz_localize(None)
    sched = live.nyse_schedule(today - pd.Timedelta(days=14), today)
    days = pd.DatetimeIndex(sched.index)
    due = days[(days + pd.Timedelta(days=1) + DUE_UTC).tz_localize("UTC") <= utc]
    if due.empty:
        raise RuntimeError(f"no NYSE session in the two weeks before {ts}")
    return pd.Timestamp(due[-1])


def check(ledger: Ledger, now: datetime, *, require_executed: bool) -> list[str]:
    """What the ledger is missing at `now`; empty when it is up to date."""
    session = due_session(now)
    day = str(session.date())
    meta = ledger.meta()
    if not meta:
        return ["the ledger has no meta.json"]

    problems = []
    if meta.get("as_of", "") < day:
        problems.append(f"last session recorded is {meta.get('as_of')}, expected {day}")
    if "start" in meta:
        equity = ledger.equity()
        last = equity[-1]["date"] if equity else None
        if last is None or last < day:
            problems.append(f"equity recorded up to {last}, expected {day}")
    if require_executed:
        target = str(live.latest_rebalance_date(session).date())
        if not ledger.executed(target):
            problems.append(f"the {target} rebalance has not been executed")
    return problems


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--ledger", type=Path, required=True, help="ledger directory")
    parser.add_argument("--require-executed", action="store_true",
                        help="also require the latest month-end rebalance to be executed")
    args = parser.parse_args(argv)

    now = datetime.now(timezone.utc)
    problems = check(Ledger(args.ledger), now, require_executed=args.require_executed)
    session = due_session(now).date()
    if problems:
        for p in problems:
            print(f"::error::{p}")
        print(f"[watchdog] the ledger is behind at {now.isoformat()} (due: {session})",
              file=sys.stderr)
        return 1
    print(f"[watchdog] the ledger is up to date through {session}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
