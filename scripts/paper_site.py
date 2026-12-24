"""
Site data for the paper-trading section: data/paper.json, from the ledger.

    python -m scripts.paper_site --ledger _ledger      # writes site/data/paper.json

The ledger lives on the `paper-ledger` branch (paper_trading/ledger.py). CI
checks that branch out and runs this before building the site; without a
ledger the file says trading has not started. Standard library only, so the
site job needs no Python packages.

Like the other site data, the payload holds derived results only: growth of
the account and of SPY since the start, counts and names. No prices, no
dollar amounts, and only executed rebalances.
"""

from __future__ import annotations

import argparse
import csv
import json
import math
from pathlib import Path
from typing import Any

from paper_trading.ledger import sent_orders   # standard library only

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "site" / "data" / "paper.json"
LEDGER_URL = "https://github.com/YuyangZ1/AlphaLoop/tree/paper-ledger"

TOP_KEYS = {"status", "start", "as_of", "next_rebalance", "ledger_url",
            "dates", "strategy", "spy", "summary", "rebalances", "holdings"}
SUMMARY_KEYS = {"sessions", "total_return", "spy_total_return", "excess_return"}
REBALANCE_KEYS = {"date", "traded_on", "names", "orders", "filled", "turnover", "added", "removed"}
HOLDINGS_KEYS = {"date", "tickers"}


def _read_json(path: Path):
    return json.loads(path.read_text())


def build_payload(ledger: Path | None) -> dict:
    empty: dict[str, Any] = {
        "status": "not_started", "start": None, "as_of": None, "next_rebalance": None,
        "ledger_url": LEDGER_URL, "dates": [], "strategy": [], "spy": [],
        "summary": None, "rebalances": [], "holdings": None,
    }
    if ledger is None or not (ledger / "meta.json").exists():
        return empty
    meta = _read_json(ledger / "meta.json")
    empty["as_of"] = meta.get("as_of")
    empty["next_rebalance"] = meta.get("next_rebalance")
    if "start" not in meta:
        return empty

    rows = []
    if (ledger / "equity.csv").exists():   # absent until Alpaca reports the first day
        with (ledger / "equity.csv").open(newline="") as f:
            rows = list(csv.DictReader(f))
    dates = [r["date"] for r in rows]
    equity = [float(r["equity"]) for r in rows]
    strategy = [e / equity[0] - 1 for e in equity] if equity else []
    spy, level = [], 1.0
    for i, r in enumerate(rows):
        if i:
            level *= 1 + float(r["spy_return"])
        spy.append(level - 1)

    records = [_read_json(p) for p in sorted((ledger / "rebalances").glob("*.json"))]
    executed = [r for r in records if r["mode"] == "executed"]
    rebalances: list[dict] = []
    held: set[str] = set()
    for r in executed:
        # Targets the broker could not trade were held as cash.
        names = {t["ticker"] for t in r["targets"]} - set(r.get("not_tradable", []))
        # Every order that reached the broker, including those of a partial
        # attempt that a later run completed; turnover per attempt's equity.
        sent = sent_orders(r)
        attempts = r.get("previous_attempts", []) + [r]
        turnover = sum(sum(abs(o["delta_dollars"]) for o in a["orders"] if o.get("order_id"))
                       / a["account_before"]["equity"] for a in attempts)
        fills = (r.get("fills") or {}).get("orders")
        rebalances.append({
            "date": r["rebalance_date"],
            "traded_on": r["session"],
            "names": len(names),
            "orders": len(sent),
            "filled": None if fills is None else sum(f["status"] == "filled" for f in fills),
            "turnover": turnover,
            "added": sorted(names - held) if held else [],
            "removed": sorted(held - names),
        })
        held = names

    payload = {
        "status": "running",
        "start": meta["start"],
        "as_of": meta.get("as_of"),
        "next_rebalance": meta.get("next_rebalance"),
        "ledger_url": LEDGER_URL,
        "dates": dates,
        "strategy": strategy,
        "spy": spy,
        "summary": {
            "sessions": len(dates),
            "total_return": strategy[-1],
            "spy_total_return": spy[-1],
            "excess_return": strategy[-1] - spy[-1],
        } if dates else None,
        "rebalances": rebalances[::-1],     # latest first
        "holdings": {"date": executed[-1]["rebalance_date"], "tickers": sorted(held)} if executed else None,
    }
    check_paper_payload(payload)
    return payload


def _keys(obj: dict, allowed: set, where: str) -> None:
    extra = set(obj) - allowed
    missing = allowed - set(obj)
    if extra:
        raise ValueError(f"{where}: unexpected keys {sorted(extra)}")
    if missing:
        raise ValueError(f"{where}: missing keys {sorted(missing)}")


def _finite(v, where: str) -> None:
    if not isinstance(v, (int, float)) or isinstance(v, bool) or not math.isfinite(v):
        raise ValueError(f"{where}: {v!r} is not a finite number")


def check_paper_payload(p: dict) -> None:
    """Content check: derived values only, consistent with each other."""
    _keys(p, TOP_KEYS, "paper")
    if p["status"] not in ("running", "not_started"):
        raise ValueError(f"paper: unknown status {p['status']!r}")
    n = len(p["dates"])
    if len(p["strategy"]) != n or len(p["spy"]) != n:
        raise ValueError("paper: dates, strategy and spy differ in length")
    if p["dates"] != sorted(set(p["dates"])):
        raise ValueError("paper: dates must be unique and increasing")
    if p["status"] == "not_started":
        if n or p["rebalances"] or p["summary"] or p["holdings"] or p["start"]:
            raise ValueError("paper: a record before trading has started")
        return

    if not p["rebalances"]:
        raise ValueError("paper: running without an executed rebalance")
    _check_rebalances(p)
    if n == 0:
        if p["summary"] is not None:
            raise ValueError("paper.summary: a summary without a series")
        return
    if p["dates"][0] != p["start"]:
        raise ValueError("paper: the series must start on the start date")
    for name in ("strategy", "spy"):
        for v in p[name]:
            _finite(v, f"paper.{name}")
            # Growth since the start, not a price or a dollar amount.
            if not -0.9 < v < 5:
                raise ValueError(f"paper.{name}: {v} is not a return since the start")
        if p[name][0] != 0:
            raise ValueError(f"paper.{name}: must start at 0")
    s = p["summary"]
    _keys(s, SUMMARY_KEYS, "paper.summary")
    if s["sessions"] != n:
        raise ValueError("paper.summary: session count differs from the series")
    for k, want in (("total_return", p["strategy"][-1]), ("spy_total_return", p["spy"][-1]),
                    ("excess_return", p["strategy"][-1] - p["spy"][-1])):
        _finite(s[k], f"paper.summary.{k}")
        if abs(s[k] - want) > 1e-12:
            raise ValueError(f"paper.summary.{k} differs from the series")


def _check_rebalances(p: dict) -> None:
    for r in p["rebalances"]:
        _keys(r, REBALANCE_KEYS, "paper.rebalances[]")
        _finite(r["turnover"], "paper.rebalances[].turnover")
        if not 0 <= r["turnover"] <= 2.5:
            raise ValueError(f"paper.rebalances[]: turnover {r['turnover']} out of range")
        if r["filled"] is not None and not 0 <= r["filled"] <= r["orders"]:
            raise ValueError("paper.rebalances[]: more fills than orders")
    _keys(p["holdings"], HOLDINGS_KEYS, "paper.holdings")
    if p["holdings"]["date"] != p["rebalances"][0]["date"]:
        raise ValueError("paper.holdings: not the latest rebalance")
    if len(p["holdings"]["tickers"]) != p["rebalances"][0]["names"]:
        raise ValueError("paper.holdings: name count differs from the latest rebalance")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--ledger", type=Path, default=None,
                        help="ledger directory (a checkout of the paper-ledger branch)")
    parser.add_argument("--out", type=Path, default=OUT)
    args = parser.parse_args()
    ledger = args.ledger if args.ledger and args.ledger.exists() else None
    payload = build_payload(ledger)
    check_paper_payload(payload)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(payload, indent=1, allow_nan=False) + "\n")
    print(f"wrote {args.out} ({payload['status']}, {len(payload['dates'])} sessions)")


if __name__ == "__main__":
    main()
