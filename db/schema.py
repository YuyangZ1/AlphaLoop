"""
Table definitions (SQLAlchemy Core) + init_db().

Three tables:

  bars           one row per (entity, ts) — the ingested time series.
                 PK (entity, ts) makes writes idempotent and gives a
                 composite index for the hot query "latest N bars for one
                 entity".

  positions      one row per (rebal_date, entity) — target weights emitted
                 by the strategy.

  orders_audit   execution log — one row per (run_id, entity), tagged with
                 a run_id so a whole batch can be pulled back for
                 inspection or replay. UNIQUE(run_id, entity) makes writes
                 idempotent: re-writing the same run overwrites each
                 entity's row instead of duplicating it.
"""

from __future__ import annotations

from sqlalchemy import (
    Column,
    Date,
    DateTime,
    Float,
    Index,
    Integer,
    MetaData,
    String,
    Table,
    Text,
    UniqueConstraint,
    text,
)

from db.engine import get_engine

metadata = MetaData()

# Long enough for every status the execution path writes, the longest being
# "partial_needs_rebalance" (23). Was 16, which rejected replay outcomes.
STATUS_LEN = 32

bars = Table(
    "bars",
    metadata,
    Column("entity", String(32), primary_key=True),
    Column("ts", DateTime(timezone=True), primary_key=True),
    Column("open", Float),
    Column("high", Float),
    Column("low", Float),
    Column("close", Float),
    Column("volume", Float),
    Column("session", String(8)),
    Index("ix_bars_entity_ts", "entity", "ts"),
)

positions = Table(
    "positions",
    metadata,
    Column("rebal_date", Date, primary_key=True),
    Column("entity", String(32), primary_key=True),
    Column("weight", Float, nullable=False),
    Index("ix_positions_date", "rebal_date"),
)

orders_audit = Table(
    "orders_audit",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("run_id", String(40), nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("entity", String(32), nullable=False),
    Column("side", String(4)),
    Column("delta_dollars", Float),
    Column("qty", Float),
    Column("notional", Float),
    Column("status", String(STATUS_LEN)),
    Column("order_id", String(64)),
    Column("error", Text),
    Index("ix_audit_run", "run_id"),
    UniqueConstraint("run_id", "entity", name="uq_audit_run_entity"),
)


def init_db() -> None:
    """Create all tables if they don't exist, and migrate older ones (idempotent)."""
    engine = get_engine()
    metadata.create_all(engine)
    # create_all never alters an existing table, so widen orders_audit.status
    # in databases created before STATUS_LEN was raised. Widening a varchar is
    # a catalog-only change in Postgres (no table rewrite).
    with engine.begin() as conn:
        current = conn.execute(text(
            "SELECT character_maximum_length FROM information_schema.columns "
            "WHERE table_name = 'orders_audit' AND column_name = 'status'"
        )).scalar()
        if current is not None and current < STATUS_LEN:
            conn.execute(text(
                f"ALTER TABLE orders_audit ALTER COLUMN status TYPE VARCHAR({STATUS_LEN})"
            ))


def ping() -> bool:
    """Return True if the database is reachable."""
    try:
        with get_engine().connect() as conn:
            conn.execute(text("SELECT 1"))
        return True
    except Exception:
        return False
