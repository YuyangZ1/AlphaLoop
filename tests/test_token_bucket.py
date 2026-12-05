"""
Token-bucket rate limiter: the in-process fallback with a fake clock, and the
Redis Lua script against a real Redis (integration).
"""

from __future__ import annotations

import threading
import uuid
from types import SimpleNamespace

import pytest

from ratelimit import token_bucket
from ratelimit.redis_client import get_redis


class FakeClock:
    def __init__(self):
        self.now = 1_000.0
        self.sleeps = []

    def monotonic(self):
        return self.now

    def time(self):
        return self.now

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.now += seconds


@pytest.fixture
def local_limiter(monkeypatch):
    clock = FakeClock()
    monkeypatch.setattr(token_bucket, "get_redis", lambda: None)
    monkeypatch.setattr(token_bucket, "time", SimpleNamespace(
        monotonic=clock.monotonic, time=clock.time, sleep=clock.sleep))
    return token_bucket.RateLimiter(max_per_min=60), clock   # 1 token / s, capacity 60


def test_local_bucket_allows_a_burst_up_to_capacity_then_waits(local_limiter):
    limiter, clock = local_limiter
    assert [limiter._acquire_local(1) for _ in range(60)] == [0.0] * 60
    assert limiter._acquire_local(1) == pytest.approx(1.0)       # next token in 1 s


def test_local_bucket_refills_with_elapsed_time_up_to_capacity(local_limiter):
    limiter, clock = local_limiter
    for _ in range(60):
        limiter._acquire_local(1)
    clock.now += 10
    assert [limiter._acquire_local(1) for _ in range(10)] == [0.0] * 10
    assert limiter._acquire_local(1) > 0
    clock.now += 10_000                                           # refill is capped
    assert sum(limiter._acquire_local(1) == 0.0 for _ in range(100)) == 60


def test_acquire_sleeps_until_a_token_is_available(local_limiter):
    limiter, clock = local_limiter
    for _ in range(60):
        limiter.acquire()
    assert clock.sleeps == []
    limiter.acquire()
    assert sum(clock.sleeps) == pytest.approx(1.0)


# ---- Redis (integration) ------------------------------------------------------

@pytest.fixture
def redis_limiter(redis_client):
    get_redis.cache_clear()
    limiter = token_bucket.RateLimiter(max_per_min=60, key=f"test:{uuid.uuid4().hex}")
    assert limiter._script is not None, "limiter fell back to the local bucket"
    yield limiter
    redis_client.delete(f"{limiter.key}:tokens", f"{limiter.key}:ts")
    get_redis.cache_clear()


def _call(limiter, now, cost=1.0):
    return float(limiter._script(keys=[limiter.key], args=[limiter.rate, limiter.capacity, now, cost]))


@pytest.mark.integration
def test_redis_bucket_burst_and_refill(redis_limiter):
    t0 = 1_700_000_000.0
    assert [_call(redis_limiter, t0) for _ in range(60)] == [0.0] * 60
    assert _call(redis_limiter, t0) == pytest.approx(1.0)
    assert _call(redis_limiter, t0 + 1.0) == 0.0                 # one token refilled
    assert _call(redis_limiter, t0 + 1.0) > 0


@pytest.mark.integration
def test_redis_bucket_is_atomic_across_concurrent_workers(redis_limiter):
    # 16 workers x 10 requests at one instant (no refill): exactly `capacity`
    # requests may be granted. A non-atomic read-then-write would grant more.
    t0 = 1_700_000_000.0
    granted = []
    lock = threading.Lock()

    def worker():
        mine = sum(_call(redis_limiter, t0) == 0.0 for _ in range(10))
        with lock:
            granted.append(mine)

    threads = [threading.Thread(target=worker) for _ in range(16)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sum(granted) == 60
