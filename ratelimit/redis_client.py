"""
Lazy, cached Redis client built from REDIS_URL.

Returns None (rather than raising) when Redis isn't configured or can't be
reached, so callers can fall back to a local path.
"""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent


@lru_cache(maxsize=1)
def get_redis():
    """Return a connected redis.Redis, or None if unavailable."""
    load_dotenv(ROOT / ".env")
    url = os.getenv("REDIS_URL", "redis://localhost:6379/0")
    try:
        import redis  # imported lazily so the dep is optional

        client = redis.Redis.from_url(url, socket_connect_timeout=1, decode_responses=True)
        client.ping()
        return client
    except Exception:
        return None
