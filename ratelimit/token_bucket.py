"""
Distributed token-bucket rate limiter.

The external market-data API allows 200 requests/min. When more than one
worker (or a scheduled job + an ad-hoc backfill) runs at once, they must
share a single budget, so the limiter lives in Redis.

`acquire()` runs a Lua script that (atomically):
    1. refills the bucket based on elapsed time since the last call,
    2. checks whether >= `cost` tokens are available,
    3. if so, decrements and returns wait=0,
    4. else returns the seconds until enough tokens exist.
Doing refill + check + decrement in one Lua call means two workers can't
both read "1 token left" and both spend it.

If Redis is unavailable, it falls back to an in-process bucket so callers
keep working (single-process correctness only).
"""

from __future__ import annotations

import threading
import time

from ratelimit.redis_client import get_redis

# KEYS[1]=bucket key  ARGV[1]=rate/sec  ARGV[2]=capacity  ARGV[3]=now  ARGV[4]=cost
_LUA = """
local tokens_key = KEYS[1] .. ':tokens'
local ts_key     = KEYS[1] .. ':ts'
local rate = tonumber(ARGV[1])
local cap  = tonumber(ARGV[2])
local now  = tonumber(ARGV[3])
local cost = tonumber(ARGV[4])

local tokens = tonumber(redis.call('get', tokens_key))
local last   = tonumber(redis.call('get', ts_key))
if tokens == nil then tokens = cap; last = now end

local delta = math.max(0, now - last)
tokens = math.min(cap, tokens + delta * rate)

local wait = 0
if tokens >= cost then
  tokens = tokens - cost
else
  wait = (cost - tokens) / rate
end

redis.call('set', tokens_key, tokens)
redis.call('set', ts_key, now)
redis.call('expire', tokens_key, 120)
redis.call('expire', ts_key, 120)
return tostring(wait)
"""


class RateLimiter:
    def __init__(self, max_per_min: int = 200, key: str = "ratelimit:api"):
        self.rate = max_per_min / 60.0        # tokens per second
        self.capacity = float(max_per_min)
        self.key = key
        self._redis = get_redis()
        self._script = self._redis.register_script(_LUA) if self._redis else None
        # in-process fallback state
        self._lock = threading.Lock()
        self._tokens = self.capacity
        self._last = time.monotonic()

    def _acquire_local(self, cost: float) -> float:
        with self._lock:
            now = time.monotonic()
            self._tokens = min(self.capacity, self._tokens + (now - self._last) * self.rate)
            self._last = now
            if self._tokens >= cost:
                self._tokens -= cost
                return 0.0
            return (cost - self._tokens) / self.rate

    def acquire(self, cost: float = 1.0) -> None:
        """Block until `cost` tokens are available, then consume them."""
        while True:
            if self._script is not None:
                try:
                    wait = float(self._script(keys=[self.key],
                                              args=[self.rate, self.capacity,
                                                    time.time(), cost]))
                except Exception:
                    wait = self._acquire_local(cost)
            else:
                wait = self._acquire_local(cost)
            if wait <= 0:
                return
            time.sleep(min(wait, 5.0))
