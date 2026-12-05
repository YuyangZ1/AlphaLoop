"""
Idempotent writers + a reader for the audit trail.

Bars, positions, and audit rows all use Postgres UPSERT (ON CONFLICT ...
DO UPDATE), each keyed on its own natural key, so re-running ingestion,
a rebalance, or a replay never creates duplicates — it overwrites the
existing (entity, ts) / (rebal_date, entity) / (run_id, entity) row.
This matches the pipeline's "reconcile to the latest state" philosophy.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Iterable

import pandas as pd
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from db.engine import get_engine
from db.schema import bars, orders_audit, positions


def _upsert(
    table, rows: list[dict], index_elements: list[str], batch_size: int = 5000
) -> int:
    """
    Batch UPSERT `rows` into `table`, keyed on index_elements.

    Writes in chunks of `batch_size` rows per statement rather than one
    INSERT for the whole list. A single statement with every row's values
    bound as parameters does not scale: Postgres caps bound parameters per
    statement at 65,535, and building one giant statement in memory for a
    large DataFrame (e.g. ~1.7M rows) can exhaust process memory before it
    ever reaches Postgres. 5,000 rows keeps parameter count (5,000 * ncols)
    safely under that cap for any table in this schema.
    """
    if not rows:
        return 0
    engine = get_engine()
    # Derive update columns from the keys actually present in a row, not
    # every table column — e.g. orders_audit.id is an autoincrement PK
    # that's never in the inserted payload, so it must never appear on
    # the right-hand side of ON CONFLICT DO UPDATE (referencing
    # excluded.id there would reassign the surrogate key on conflict).
    update_cols = [c for c in rows[0].keys() if c not in index_elements]
    with engine.begin() as conn:
        for i in range(0, len(rows), batch_size):
            chunk = rows[i : i + batch_size]
            stmt = pg_insert(table).values(chunk)
            if update_cols:
                stmt = stmt.on_conflict_do_update(
                    index_elements=index_elements,
                    set_={c: stmt.excluded[c] for c in update_cols},
                )
            else:
                stmt = stmt.on_conflict_do_nothing(index_elements=index_elements)
            conn.execute(stmt)
    return len(rows)


def write_bars(df: pd.DataFrame) -> int:
    """
    Persist a bars DataFrame. Expects columns:
        entity (or ticker), ts (or timestamp), open, high, low, close,
        volume, [session]
    Returns the number of rows written.
    """
    df = df.rename(columns={"ticker": "entity", "timestamp": "ts"})
    cols = ["entity", "ts", "open", "high", "low", "close", "volume"]
    if "session" in df.columns:
        cols.append("session")
    rows = df[[c for c in cols if c in df.columns]].to_dict("records")
    return _upsert(bars, rows, index_elements=["entity", "ts"])


def write_positions(df: pd.DataFrame) -> int:
    """Persist target positions. Expects: date (or rebal_date), entity/ticker, weight."""
    df = df.rename(columns={"ticker": "entity", "date": "rebal_date"})
    rows = df[["rebal_date", "entity", "weight"]].to_dict("records")
    return _upsert(positions, rows, index_elements=["rebal_date", "entity"])


def write_audit(records: Iterable[dict], run_id: str) -> int:
    """
    Upsert order-execution records for one run, keyed on (run_id, entity).
    Each record is the dict emitted by
    paper_trading.rebalance.submit_orders(). Idempotent: calling this
    again with the same run_id (e.g. a retry, or a replay) overwrites
    each entity's row with its latest status instead of duplicating it.
    Returns the number of rows processed.
    """
    now = datetime.now(timezone.utc)
    rows = []
    for r in records:
        rows.append(
            {
                "run_id": run_id,
                "created_at": now,
                "entity": r.get("ticker") or r.get("entity"),
                "side": r.get("side"),
                "delta_dollars": r.get("delta_dollars"),
                "qty": r.get("qty"),
                "notional": r.get("notional"),
                "status": r.get("status"),
                "order_id": r.get("order_id"),
                "error": r.get("error"),
            }
        )
    return _upsert(orders_audit, rows, index_elements=["run_id", "entity"])


def read_audit(run_id: str | None = None, limit: int = 200) -> list[dict]:
    """Read audit rows, optionally filtered to one run_id (newest first)."""
    stmt = select(orders_audit)
    if run_id:
        stmt = stmt.where(orders_audit.c.run_id == run_id)
    stmt = stmt.order_by(orders_audit.c.id.desc()).limit(limit)
    with get_engine().connect() as conn:
        return [dict(row._mapping) for row in conn.execute(stmt)]
