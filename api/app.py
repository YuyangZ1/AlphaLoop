"""
Flask service that turns the CLI pipeline into an HTTP API.

Endpoints
---------
GET  /health              liveness + dependency status (db, redis)
GET  /status              row counts + latest rebalance date
POST /ingest              persist bars into Postgres (from the ingested
                          Parquet, or a live pull if ?live=true), returns count
POST /rebalance           plan orders to reconcile the account to target;
                          dry_run defaults TRUE (safe). Logs an audit trail
                          to Postgres under a generated run_id.
POST /rebalance/replay    re-attempt a past run_id's orders that didn't
                          already go through; dry-run rows and orders
                          already filled/accepted are left alone.
GET  /audit?run_id=...    read back the audit trail for a run

Design notes
------------
- Reads/writes go through the db/ layer (indexed Postgres), not Parquet, so
  the service can serve point lookups and concurrent writes.
- /rebalance defaults to dry-run and reuses paper_trading.rebalance, so the
  same order-planning logic backs both the CLI and the API.
- Every dependency (Postgres, Redis, broker keys) is probed defensively:
  a missing dependency yields a clean JSON error, never a 500 stack trace.
"""

from __future__ import annotations

import uuid
from pathlib import Path

import pandas as pd
from flask import Flask, jsonify, request

ROOT = Path(__file__).resolve().parent.parent
ALPACA_DIR = ROOT / "data" / "alpaca"
CLEAN_DIR = ROOT / "data" / "clean"

app = Flask(__name__)


@app.get("/health")
def health():
    from db.schema import ping as db_ping
    from ratelimit import get_redis

    return jsonify(
        status="ok",
        db=db_ping(),
        redis=get_redis() is not None,
    )


@app.get("/status")
def status():
    from sqlalchemy import func, select

    from db import get_engine
    from db.schema import bars, orders_audit, positions

    try:
        with get_engine().connect() as conn:
            n_bars = conn.execute(select(func.count()).select_from(bars)).scalar()
            n_pos = conn.execute(select(func.count()).select_from(positions)).scalar()
            n_audit = conn.execute(
                select(func.count()).select_from(orders_audit)
            ).scalar()
            last_rebal = conn.execute(
                select(func.max(positions.c.rebal_date))
            ).scalar()
        return jsonify(
            bars=n_bars, positions=n_pos, audit_rows=n_audit,
            last_rebalance=str(last_rebal) if last_rebal else None,
        )
    except Exception as e:
        return jsonify(error=f"database not ready: {e}"), 503


@app.post("/ingest")
def ingest():
    """
    Persist bars into Postgres. Default source is the already-ingested
    Parquet (data/alpaca/extended_hours_bars.parquet); pass ?live=true to
    pull fresh bars from the rate-limited client first.
    """
    from db import init_db, write_bars

    live = request.args.get("live", "false").lower() == "true"
    try:
        init_db()
        if live:
            from alpaca_data import fetch_extended

            fetch_extended.main()  # rate-limited pull -> Parquet
        src = ALPACA_DIR / "extended_hours_bars.parquet"
        if not src.exists():
            return jsonify(error=f"{src.name} not found; run ingestion first"), 404
        df = pd.read_parquet(src)
        n = write_bars(df)
        return jsonify(persisted_rows=n, entities=int(df["ticker"].nunique()))
    except Exception as e:
        return jsonify(error=str(e)), 500


@app.post("/rebalance")
def rebalance():
    """
    Plan the orders that move the account to the strategy target.
    dry_run defaults to true (nothing is submitted). Audit trail is written
    to Postgres under a run_id, which is returned so the caller can GET
    /audit?run_id=... afterwards.
    """
    from db import init_db, write_audit

    dry_run = request.args.get("dry_run", "true").lower() != "false"
    run_id = uuid.uuid4().hex[:12]
    try:
        from paper_trading.client import get_data_client, get_trading_client
        from paper_trading.rebalance import (
            get_current_account,
            get_latest_prices,
            load_latest_target_positions,
            plan_orders,
            submit_orders,
        )

        trading = get_trading_client()
        data = get_data_client()
        targets = load_latest_target_positions()
        account = get_current_account(trading)
        # Need prices for currently-held names too, not just targets —
        # a name that dropped out of the target portfolio still needs a
        # price to compute its exit order. Without this, plan_orders()
        # sees last_price=0 for any such name and silently skips selling
        # it. Matches paper_trading/run.py's CLI behavior.
        needed = set(targets["ticker"]) | set(account["positions"])
        prices = get_latest_prices(data, sorted(needed))
        orders = plan_orders(targets, account, prices)
        results = submit_orders(trading, orders, dry_run=dry_run)

        init_db()
        n = write_audit(results, run_id=run_id)
        return jsonify(
            run_id=run_id, dry_run=dry_run,
            planned=len(results), audit_rows=n, orders=results,
        )
    except Exception as e:
        return jsonify(run_id=run_id, error=str(e)), 502


@app.post("/rebalance/replay")
def rebalance_replay():
    """
    Replay a previously logged run: re-attempt any of its orders that
    didn't already go through (dry-run rows are skipped; orders already
    filled/accepted at Alpaca are left alone). Writes the outcome back to
    Postgres under the SAME run_id — safe because write_audit is now an
    upsert keyed on (run_id, entity), so this updates each entity's row
    rather than duplicating it.
    """
    from db import init_db, write_audit

    run_id = request.args.get("run_id")
    if not run_id:
        return jsonify(error="run_id query param required"), 400
    try:
        from paper_trading.client import get_trading_client
        from paper_trading.rebalance import replay_run

        trading = get_trading_client()
        results = replay_run(run_id, trading)

        init_db()
        n = write_audit(results, run_id=run_id)
        return jsonify(
            run_id=run_id, replayed=len(results), audit_rows=n, orders=results,
        )
    except Exception as e:
        return jsonify(run_id=run_id, error=str(e)), 502


@app.get("/audit")
def audit():
    from db import read_audit

    run_id = request.args.get("run_id")
    try:
        return jsonify(run_id=run_id, rows=read_audit(run_id))
    except Exception as e:
        return jsonify(error=str(e)), 503


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=8000, debug=False)
