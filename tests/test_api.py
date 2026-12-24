"""
The Flask service (api/app.py) and the Redis quote cache.

The unit tests replace the broker, the market-data client and the database
writers with fakes, so they run with no services and never reach Alpaca.
The integration tests at the end use the real PostgreSQL and Redis from
conftest.py; the broker stays fake there too.
"""

from __future__ import annotations

from datetime import datetime, timezone

import pandas as pd
import pytest
from sqlalchemy import delete, func, select

import db
import paper_trading.client as broker_client
import paper_trading.rebalance as rebalance
from api import app as api_module
from ratelimit.quote_cache import QuoteCache

TARGETS = pd.DataFrame({"ticker": ["AAA", "BBB"], "weight": [0.5, 0.5]})
# Holds CCC, which is not in the target: the plan must sell it.
ACCOUNT = {
    "equity": 10_000.0, "cash": 7_000.0, "buying_power": 7_000.0,
    "positions": {"CCC": {"qty": 10.0, "market_value": 3_000.0, "avg_entry_price": 290.0}},
}
PRICES = {"AAA": 50.0, "BBB": 25.0, "CCC": 300.0}


class NoBroker:
    """Fails the test if anything touches the broker."""

    def __getattr__(self, name):
        raise AssertionError(f"broker.{name} called")


@pytest.fixture
def client():
    return api_module.app.test_client()


@pytest.fixture
def fake_market(monkeypatch):
    """Broker and market data replaced; returns the tickers prices were asked for."""
    asked: list[list[str]] = []

    def prices(_data, tickers):
        asked.append(list(tickers))
        return {t: PRICES[t] for t in tickers}

    monkeypatch.setattr(broker_client, "get_trading_client", lambda: NoBroker())
    monkeypatch.setattr(broker_client, "get_data_client", lambda: NoBroker())
    monkeypatch.setattr(rebalance, "load_latest_target_positions", lambda: TARGETS)
    monkeypatch.setattr(rebalance, "get_current_account", lambda _t: ACCOUNT)
    monkeypatch.setattr(rebalance, "get_latest_prices", prices)
    return asked


@pytest.fixture
def fake_db(monkeypatch):
    """Database writers replaced; returns what was written."""
    written: dict = {}

    def write_audit(results, run_id):
        written["audit"] = (run_id, list(results))
        return len(results)

    def write_bars(df):
        written["bars"] = df
        return len(df)

    monkeypatch.setattr(db, "init_db", lambda: None)
    monkeypatch.setattr(db, "write_audit", write_audit)
    monkeypatch.setattr(db, "write_bars", write_bars)
    return written


# --- /rebalance -------------------------------------------------------------

def test_rebalance_is_a_dry_run_by_default_and_logs_every_order(client, fake_market, fake_db):
    resp = client.post("/rebalance")
    assert resp.status_code == 200
    body = resp.get_json()
    assert body["dry_run"] is True
    assert {o["ticker"]: o["side"] for o in body["orders"]} == {"AAA": "buy", "BBB": "buy", "CCC": "sell"}
    assert all(o["status"] == "dry-run" for o in body["orders"])
    run_id, logged = fake_db["audit"]
    assert run_id == body["run_id"] and len(logged) == body["planned"] == body["audit_rows"] == 3


def test_rebalance_prices_names_held_but_no_longer_targeted(client, fake_market, fake_db):
    client.post("/rebalance")
    # Without CCC's price the plan would skip its exit and keep the position.
    assert fake_market == [["AAA", "BBB", "CCC"]]


def test_rebalance_sells_the_whole_dropped_position(client, fake_market, fake_db):
    orders = client.post("/rebalance").get_json()["orders"]
    ccc = next(o for o in orders if o["ticker"] == "CCC")
    assert ccc["qty"] == 10.0 and ccc["delta_dollars"] == -3_000.0


def test_rebalance_reports_a_broker_failure_with_its_run_id(client, monkeypatch, fake_db):
    def no_keys():
        raise RuntimeError("ALPACA_API_KEY / ALPACA_SECRET not found in .env.")

    monkeypatch.setattr(broker_client, "get_trading_client", no_keys)
    resp = client.post("/rebalance")
    assert resp.status_code == 502
    body = resp.get_json()
    assert "ALPACA_API_KEY" in body["error"] and len(body["run_id"]) == 12
    assert "audit" not in fake_db


# --- /rebalance/replay ------------------------------------------------------

def test_replay_needs_a_run_id(client):
    resp = client.post("/rebalance/replay")
    assert resp.status_code == 400
    assert resp.get_json() == {"error": "run_id query param required"}


def test_replay_writes_back_under_the_same_run_id(client, monkeypatch, fake_db):
    replayed = [{"ticker": "AAA", "status": "already_done"}]
    monkeypatch.setattr(broker_client, "get_trading_client", lambda: NoBroker())
    monkeypatch.setattr(rebalance, "replay_run", lambda run_id, _t: replayed)
    body = client.post("/rebalance/replay?run_id=abc123").get_json()
    assert body["run_id"] == "abc123" and body["replayed"] == 1
    assert fake_db["audit"] == ("abc123", replayed)


def test_replay_reports_a_failure(client, monkeypatch, fake_db):
    def boom(run_id, _t):
        raise RuntimeError("audit trail unreadable")

    monkeypatch.setattr(broker_client, "get_trading_client", lambda: NoBroker())
    monkeypatch.setattr(rebalance, "replay_run", boom)
    resp = client.post("/rebalance/replay?run_id=abc123")
    assert resp.status_code == 502
    assert resp.get_json() == {"run_id": "abc123", "error": "audit trail unreadable"}


# --- /ingest ----------------------------------------------------------------

def test_ingest_without_the_parquet_says_so(client, monkeypatch, tmp_path, fake_db):
    monkeypatch.setattr(api_module, "ALPACA_DIR", tmp_path)
    resp = client.post("/ingest")
    assert resp.status_code == 404
    assert "extended_hours_bars.parquet not found" in resp.get_json()["error"]


def test_ingest_persists_the_parquet(client, monkeypatch, tmp_path, fake_db):
    ts = pd.Timestamp("2026-12-01 14:30", tz="UTC")
    df = pd.DataFrame({
        "ticker": ["AAA", "AAA", "BBB"], "timestamp": [ts, pd.Timestamp("2026-12-01 14:31", tz="UTC"), ts],
        "open": 1.0, "high": 1.0, "low": 1.0, "close": 1.0, "volume": 100.0,
    })
    df.to_parquet(tmp_path / "extended_hours_bars.parquet")
    monkeypatch.setattr(api_module, "ALPACA_DIR", tmp_path)
    resp = client.post("/ingest")
    assert resp.status_code == 200
    assert resp.get_json() == {"persisted_rows": 3, "entities": 2}
    assert len(fake_db["bars"]) == 3


def test_ingest_reports_a_database_failure(client, monkeypatch):
    def down():
        raise RuntimeError("connection refused")

    monkeypatch.setattr(db, "init_db", down)
    resp = client.post("/ingest")
    assert resp.status_code == 500
    assert resp.get_json() == {"error": "connection refused"}


# --- /status and /audit without a database ----------------------------------

def test_status_without_a_database_is_503(client, monkeypatch):
    def down():
        raise RuntimeError("connection refused")

    monkeypatch.setattr(db, "get_engine", down)
    resp = client.get("/status")
    assert resp.status_code == 503
    assert resp.get_json()["error"].startswith("database not ready")


def test_audit_without_a_database_is_503(client, monkeypatch):
    def down(run_id=None):
        raise RuntimeError("connection refused")

    monkeypatch.setattr(db, "read_audit", down)
    resp = client.get("/audit?run_id=abc123")
    assert resp.status_code == 503


# --- QuoteCache, unit ---------------------------------------------------------

class FakeRedis:
    def __init__(self, fail_get=False, fail_set=False):
        self.store: dict[str, str] = {}
        self.ttls: dict[str, int] = {}
        self.fail_get, self.fail_set = fail_get, fail_set

    def get(self, key):
        if self.fail_get:
            raise ConnectionError("redis went away")
        return self.store.get(key)

    def setex(self, key, ttl, value):
        if self.fail_set:
            raise ConnectionError("redis went away")
        self.store[key], self.ttls[key] = str(value), ttl


def _cache(redis, ttl=5):
    cache = QuoteCache.__new__(QuoteCache)
    cache.ttl, cache.prefix, cache._redis = ttl, "quote:", redis
    return cache


class Counter:
    def __init__(self, price=101.5):
        self.calls, self.price = 0, price

    def __call__(self, entity):
        self.calls += 1
        return self.price


def test_cache_fetches_once_then_serves_the_cached_price():
    redis, fetch = FakeRedis(), Counter()
    cache = _cache(redis, ttl=7)
    assert cache.get_or_fetch("AAA", fetch) == 101.5
    assert cache.get_or_fetch("AAA", fetch) == 101.5
    assert fetch.calls == 1
    assert redis.ttls == {"quote:AAA": 7}


def test_cache_keys_are_per_entity():
    fetch = Counter()
    cache = _cache(FakeRedis())
    cache.get_or_fetch("AAA", fetch)
    cache.get_or_fetch("BBB", fetch)
    assert fetch.calls == 2


def test_cache_without_redis_always_fetches():
    fetch = Counter()
    cache = _cache(None)
    cache.get_or_fetch("AAA", fetch)
    cache.get_or_fetch("AAA", fetch)
    assert fetch.calls == 2


def test_cache_falls_back_to_fetching_when_redis_fails():
    fetch = Counter()
    assert _cache(FakeRedis(fail_get=True)).get_or_fetch("AAA", fetch) == 101.5
    assert _cache(FakeRedis(fail_set=True)).get_or_fetch("AAA", fetch) == 101.5
    assert fetch.calls == 2


# --- integration: real PostgreSQL and Redis -----------------------------------

@pytest.mark.integration
def test_status_counts_match_the_database(client, pg_engine):
    from db.schema import bars, orders_audit, positions

    with pg_engine.connect() as conn:
        expected = {name: conn.execute(select(func.count()).select_from(t)).scalar()
                    for name, t in [("bars", bars), ("positions", positions), ("audit_rows", orders_audit)]}
    body = client.get("/status").get_json()
    assert {k: body[k] for k in expected} == expected


@pytest.mark.integration
def test_rebalance_audit_and_replay_round_trip(client, pg_engine, fake_market):
    from db.schema import orders_audit

    run_id = client.post("/rebalance").get_json()["run_id"]
    try:
        rows = client.get(f"/audit?run_id={run_id}").get_json()["rows"]
        assert sorted(r["entity"] for r in rows) == ["AAA", "BBB", "CCC"]
        assert {r["status"] for r in rows} == {"dry-run"}

        # A replay never turns a dry run into a real order, nor does a second
        # replay of the rows the first one rewrote: NoBroker would fail the test.
        for _ in range(2):
            body = client.post(f"/rebalance/replay?run_id={run_id}").get_json()
            assert {o["status"] for o in body["orders"]} == {"skipped_dry_run"}
            rows = client.get(f"/audit?run_id={run_id}").get_json()["rows"]
            assert len(rows) == 3 and {r["status"] for r in rows} == {"skipped_dry_run"}
    finally:
        with pg_engine.begin() as conn:
            conn.execute(delete(orders_audit).where(orders_audit.c.run_id == run_id))


@pytest.mark.integration
def test_quote_cache_on_real_redis(redis_client):
    from ratelimit.redis_client import get_redis

    get_redis.cache_clear()
    entity = f"T{datetime.now(timezone.utc).strftime('%H%M%S%f')}"
    cache = QuoteCache(ttl_seconds=30, prefix="test-quote:")
    fetch = Counter(42.25)
    try:
        assert cache.get_or_fetch(entity, fetch) == 42.25
        assert cache.get_or_fetch(entity, fetch) == 42.25
        assert fetch.calls == 1
        assert 0 < redis_client.ttl(f"test-quote:{entity}") <= 30
    finally:
        redis_client.delete(f"test-quote:{entity}")
