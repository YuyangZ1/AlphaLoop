"""
Idempotent writers against a real PostgreSQL (integration). Rows written here
use a unique prefix and are deleted afterwards.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime, timezone

import pandas as pd
import pytest
from sqlalchemy import delete, func, select

from db import read_audit, write_audit, write_bars, write_positions
from db.schema import bars, orders_audit, positions
from paper_trading.rebalance import replay_run

pytestmark = pytest.mark.integration

# Every status the execution path can store in the audit trail.
ALL_STATUSES = ["dry-run", "submitted", "error", "skipped_dry_run", "already_done",
                "partial_needs_rebalance", "unknown_needs_check"]


@pytest.fixture
def tag(pg_engine):
    tag = f"T{uuid.uuid4().hex[:8]}"
    yield tag
    with pg_engine.begin() as conn:
        conn.execute(delete(orders_audit).where(orders_audit.c.run_id.like(f"{tag}%")))
        conn.execute(delete(bars).where(bars.c.entity.like(f"{tag}%")))
        conn.execute(delete(positions).where(positions.c.entity.like(f"{tag}%")))


def _count(engine, table, column, prefix):
    with engine.connect() as conn:
        return conn.execute(
            select(func.count()).select_from(table).where(column.like(f"{prefix}%"))
        ).scalar()


def _record(ticker, status, order_id=None):
    return {"ticker": ticker, "side": "buy", "delta_dollars": 100.0, "qty": None,
            "notional": 100.0, "status": status, "order_id": order_id, "error": None}


def test_audit_rewrite_updates_rows_instead_of_duplicating(pg_engine, tag):
    run = f"{tag}-run"
    write_audit([_record("AAA", "error"), _record("BBB", "submitted", "o-1")], run_id=run)
    ids_before = {r["entity"]: r["id"] for r in read_audit(run_id=run)}

    write_audit([_record("AAA", "submitted", "o-2"), _record("BBB", "submitted", "o-1")], run_id=run)
    after = {r["entity"]: r for r in read_audit(run_id=run)}

    assert _count(pg_engine, orders_audit, orders_audit.c.run_id, run) == 2
    assert after["AAA"]["status"] == "submitted" and after["AAA"]["order_id"] == "o-2"
    assert {e: r["id"] for e, r in after.items()} == ids_before   # surrogate keys unchanged


@pytest.mark.parametrize("status", ALL_STATUSES)
def test_audit_stores_every_status_the_executor_produces(pg_engine, tag, status):
    run = f"{tag}-run"
    write_audit([_record("AAA", status)], run_id=run)
    assert read_audit(run_id=run)[0]["status"] == status


def test_init_db_widens_status_column_in_existing_databases(pg_engine):
    from sqlalchemy import text

    from db.schema import STATUS_LEN, init_db

    def status_len():
        with pg_engine.connect() as conn:
            return conn.execute(text(
                "SELECT character_maximum_length FROM information_schema.columns "
                "WHERE table_name = 'orders_audit' AND column_name = 'status'")).scalar()

    with pg_engine.begin() as conn:   # recreate the original, too-narrow column
        conn.execute(text("ALTER TABLE orders_audit ALTER COLUMN status TYPE VARCHAR(16)"))
    assert status_len() == 16
    init_db()
    init_db()                         # second call is a no-op
    assert status_len() == STATUS_LEN


def test_replay_results_round_trip_through_the_audit_trail(pg_engine, tag):
    # A dry-run row replayed and written back must still be skipped on the
    # next replay: the stored status has to survive the database.
    run = f"{tag}-run"
    write_audit([_record("AAA", "dry-run")], run_id=run)
    for _ in range(2):
        results = replay_run(run, trading=None)
        assert [r["status"] for r in results] == ["skipped_dry_run"]
        write_audit(results, run_id=run)
    assert read_audit(run_id=run)[0]["status"] == "skipped_dry_run"


def test_bar_upsert_is_idempotent_across_batches(pg_engine, tag):
    ts = pd.date_range("2024-01-02 14:30", periods=12, freq="min", tz="UTC")
    df = pd.DataFrame({"ticker": f"{tag}X", "timestamp": ts, "open": 1.0, "high": 1.0,
                       "low": 1.0, "close": range(12), "volume": 10.0})
    assert write_bars(df) == 12
    assert write_bars(df.assign(close=df["close"] + 100)) == 12
    assert _count(pg_engine, bars, bars.c.entity, tag) == 12
    with pg_engine.connect() as conn:
        closes = conn.execute(select(bars.c.close).where(bars.c.entity == f"{tag}X")
                              .order_by(bars.c.ts)).scalars().all()
    assert closes == [float(c + 100) for c in range(12)]


def test_position_upsert_overwrites_weights(pg_engine, tag):
    df = pd.DataFrame({"date": [date(2024, 1, 31)] * 2, "ticker": [f"{tag}A", f"{tag}B"],
                       "weight": [0.5, 0.5]})
    write_positions(df)
    write_positions(df.assign(weight=[0.25, 0.75]))
    with pg_engine.connect() as conn:
        rows = dict(conn.execute(select(positions.c.entity, positions.c.weight)
                                 .where(positions.c.entity.like(f"{tag}%"))).all())
    assert rows == {f"{tag}A": 0.25, f"{tag}B": 0.75}


def test_health_endpoint_reports_both_dependencies(pg_engine, redis_client):
    from api.app import app
    from ratelimit.redis_client import get_redis

    get_redis.cache_clear()
    resp = app.test_client().get("/health")
    assert resp.status_code == 200
    assert resp.get_json() == {"status": "ok", "db": True, "redis": True}
