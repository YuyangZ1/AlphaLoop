"""
Short-TTL latest-quote cache.

The execution path prices every target entity on each run. Within a single
rebalance (and across retries), the same entity is often priced repeatedly;
a few-second Redis cache collapses those into one upstream call while never
serving a stale-enough price to matter. TTL expiry is native to Redis, so
there's no sweeper to maintain.

Falls back to a pass-through (always fetch) when Redis is unavailable.
"""

from __future__ import annotations

from typing import Callable

from ratelimit.redis_client import get_redis


class QuoteCache:
    def __init__(self, ttl_seconds: int = 5, prefix: str = "quote:"):
        self.ttl = ttl_seconds
        self.prefix = prefix
        self._redis = get_redis()

    def get_or_fetch(self, entity: str, fetch: Callable[[str], float]) -> float:
        """Return a cached price for `entity`, else call fetch() and cache it."""
        if self._redis is None:
            return fetch(entity)
        key = self.prefix + entity
        try:
            cached = self._redis.get(key)
            if cached is not None:
                return float(cached)
        except Exception:
            return fetch(entity)
        price = fetch(entity)
        try:
            self._redis.setex(key, self.ttl, price)
        except Exception:
            pass
        return price
