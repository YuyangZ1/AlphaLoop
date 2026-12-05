"""
Redis-backed rate limiting + quote caching for the ingestion / execution
paths.

Why Redis (and not, say, a Python `time.sleep` counter or a Postgres row)?
The limiter and cache are *cross-process, short-lived, high-churn* state:
every worker that talks to the external API must share one token budget,
and quotes expire in seconds. Redis gives atomic counters (via a Lua
script, so check-and-decrement can't race across workers) and native TTL
expiry — a relational store would need locking + a sweeper for the same
job. A plain in-process counter would let N workers each send 200 req/min.

Both helpers degrade gracefully: if REDIS_URL is unset or Redis is
unreachable, the limiter falls back to an in-process token bucket and the
cache becomes a pass-through, so the existing CLI scripts keep working with
no Redis running.
"""

from ratelimit.redis_client import get_redis
from ratelimit.token_bucket import RateLimiter
from ratelimit.quote_cache import QuoteCache

__all__ = ["get_redis", "RateLimiter", "QuoteCache"]
