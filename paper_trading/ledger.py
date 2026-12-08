"""
The paper-trading ledger: what was traded and what the account was worth.

The scheduled workflow keeps the ledger on its own branch, `paper-ledger`,
and commits it after every run, so each day's record stays in the history.
The directory holds:

    meta.json                 start date, last session recorded, next rebalance
    equity.csv                date, equity, spy_return (one row per session)
    rebalances/YYYY-MM-DD.json  one file per month-end rebalance: the data
                              used, the target weights, the account before
                              trading, every order sent and, once known,
                              its fill

Every write replaces a whole file with its new contents, so running the
same day twice leaves the same ledger.
"""

from __future__ import annotations

import csv
import json
import math
from pathlib import Path

def sent_orders(record: dict) -> list[dict]:
    """Orders of a rebalance that reached the broker, earlier attempts first.

    A partial attempt's accepted orders are real trades, so their fills
    belong to the rebalance as much as those of the attempt that completed it.
    """
    attempts = record.get("previous_attempts", []) + [record]
    return [o for a in attempts for o in a["orders"] if o.get("order_id")]


TERMINAL_ORDER_STATES = {"filled", "canceled", "expired", "rejected", "replaced", "done_for_day"}


class Ledger:
    def __init__(self, root: Path):
        self.root = Path(root)

    # ---------------------------------------------------------------- meta
    @property
    def meta_path(self) -> Path:
        return self.root / "meta.json"

    def meta(self) -> dict:
        if not self.meta_path.exists():
            return {}
        return json.loads(self.meta_path.read_text())

    def write_meta(self, meta: dict) -> None:
        self._write_json(self.meta_path, meta)

    # ---------------------------------------------------------- rebalances
    @property
    def rebalance_dir(self) -> Path:
        return self.root / "rebalances"

    def rebalance_path(self, date: str) -> Path:
        return self.rebalance_dir / f"{date}.json"

    def rebalance(self, date: str) -> dict | None:
        p = self.rebalance_path(date)
        return json.loads(p.read_text()) if p.exists() else None

    def rebalances(self) -> list[dict]:
        if not self.rebalance_dir.exists():
            return []
        return [json.loads(p.read_text()) for p in sorted(self.rebalance_dir.glob("*.json"))]

    def write_rebalance(self, record: dict) -> None:
        existing = self.rebalance(record["rebalance_date"])
        if existing is not None and existing["mode"] == "executed":
            raise RuntimeError(
                f"the {record['rebalance_date']} rebalance was already executed; "
                "it is never overwritten"
            )
        self._write_json(self.rebalance_path(record["rebalance_date"]), record)

    def update_fills(self, date: str, fills: list[dict], checked_at: str) -> None:
        """Record the latest state of an executed rebalance's orders."""
        record = self.rebalance(date)
        if record is None or record["mode"] != "executed":
            raise ValueError(f"no executed rebalance on {date}")
        record["fills"] = {"checked_at": checked_at, "orders": fills}
        self._write_json(self.rebalance_path(date), record)

    def executed(self, date: str) -> bool:
        record = self.rebalance(date)
        return record is not None and record["mode"] == "executed"

    def open_fill_checks(self) -> list[dict]:
        """Executed rebalances with an order that has not reached a final state."""
        out = []
        for r in self.rebalances():
            if r["mode"] != "executed":
                continue
            sent = sent_orders(r)
            fills = (r.get("fills") or {}).get("orders")
            if fills is None:
                if sent:
                    out.append(r)
                continue
            if len(fills) < len(sent) or any(f["status"] not in TERMINAL_ORDER_STATES for f in fills):
                out.append(r)
        return out

    # -------------------------------------------------------------- equity
    @property
    def equity_path(self) -> Path:
        return self.root / "equity.csv"

    def equity(self) -> list[dict]:
        if not self.equity_path.exists():
            return []
        with self.equity_path.open(newline="") as f:
            rows = list(csv.DictReader(f))
        return [
            {"date": r["date"], "equity": float(r["equity"]),
             "spy_return": float(r["spy_return"]) if r["spy_return"] else None}
            for r in rows
        ]

    def write_equity(self, rows: list[dict]) -> None:
        dates = [r["date"] for r in rows]
        if dates != sorted(set(dates)):
            raise ValueError("equity rows must have unique, increasing dates")
        for r in rows:
            if not (math.isfinite(r["equity"]) and r["equity"] > 0):
                raise ValueError(f"bad equity on {r['date']}: {r['equity']}")
        self.root.mkdir(parents=True, exist_ok=True)
        tmp = self.equity_path.with_suffix(".tmp")
        with tmp.open("w", newline="") as f:
            w = csv.writer(f, lineterminator="\n")
            w.writerow(["date", "equity", "spy_return"])
            for r in rows:
                spy = "" if r["spy_return"] is None else repr(float(r["spy_return"]))
                w.writerow([r["date"], f"{r['equity']:.2f}", spy])
        tmp.replace(self.equity_path)

    # ------------------------------------------------------------- helpers
    def _write_json(self, path: Path, obj) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(obj, indent=2, sort_keys=False, allow_nan=False) + "\n")
        tmp.replace(path)
