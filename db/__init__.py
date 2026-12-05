"""
PostgreSQL persistence layer.

The research pipeline writes its outputs to Parquet on disk, which is great
for analytical scans but is not a serving store: the Flask service (see
`api/`) needs indexed point lookups (latest bars for one entity, the audit
trail for one run) and concurrent writes from ingestion + execution.

This package adds a thin Postgres layer on top of the existing pipeline:

    db.engine   -> a pooled SQLAlchemy engine built from env
    db.schema   -> table definitions + init_db()
    db.writer   -> idempotent upsert writers for bars / positions / audit

It is intentionally additive — nothing in the original pipeline depends on
it, so the Parquet path still works with no database running.
"""

from db.engine import get_engine
from db.schema import init_db, bars, positions, orders_audit
from db.writer import write_bars, write_positions, write_audit, read_audit

__all__ = [
    "get_engine",
    "init_db",
    "bars",
    "positions",
    "orders_audit",
    "write_bars",
    "write_positions",
    "write_audit",
    "read_audit",
]
