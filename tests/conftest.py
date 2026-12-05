"""
Shared fixtures.

Unit tests need nothing but the Python dependencies. Tests marked
`integration` talk to a real PostgreSQL and Redis, located by:

    TEST_DATABASE_URL   default postgresql+psycopg2://quant:quant@localhost:55432/quant_test
    TEST_REDIS_URL      default redis://localhost:56379/0

The test URLs are copied into DATABASE_URL / REDIS_URL before any project
module builds a connection, so a developer's .env (which may point at a real
database) is never used by the tests.

When a service is unreachable, integration tests are skipped locally. In CI,
ALPHALOOP_REQUIRE_SERVICES=1 turns that skip into a failure, so a broken
service container cannot make the suite pass silently.
"""

from __future__ import annotations

import os

import pytest

TEST_DATABASE_URL = os.getenv(
    "TEST_DATABASE_URL", "postgresql+psycopg2://quant:quant@localhost:55432/quant_test"
)
TEST_REDIS_URL = os.getenv("TEST_REDIS_URL", "redis://localhost:56379/0")

os.environ["DATABASE_URL"] = TEST_DATABASE_URL
os.environ["REDIS_URL"] = TEST_REDIS_URL

REQUIRE_SERVICES = os.getenv("ALPHALOOP_REQUIRE_SERVICES") == "1"


def _unavailable(what: str, err: Exception):
    msg = f"{what} not reachable: {err}"
    if REQUIRE_SERVICES:
        pytest.fail(msg)
    pytest.skip(msg)


@pytest.fixture(scope="session")
def pg_engine():
    """A SQLAlchemy engine on the test database, with the schema created."""
    from db.engine import get_engine
    from db.schema import init_db

    get_engine.cache_clear()
    engine = get_engine()
    try:
        init_db()
    except Exception as e:  # noqa: BLE001
        _unavailable("PostgreSQL", e)
    yield engine
    engine.dispose()


@pytest.fixture(scope="session")
def redis_client():
    """A Redis client on the test instance."""
    import redis

    client = redis.Redis.from_url(TEST_REDIS_URL, decode_responses=True)
    try:
        client.ping()
    except Exception as e:  # noqa: BLE001
        _unavailable("Redis", e)
    return client
