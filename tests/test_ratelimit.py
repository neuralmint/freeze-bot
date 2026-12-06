from __future__ import annotations

import pytest

from freeze_bot.ratelimit import NoopLimiter, TokenBucket

from .helpers import FakeClock


def test_burst_does_not_sleep():
    clock = FakeClock()
    bucket = TokenBucket(rate=2, burst=2, clock=clock, sleep=clock.sleep)
    assert bucket.acquire() == 0
    assert bucket.acquire() == 0
    assert clock.sleeps == []


def test_third_acquire_waits_for_refill():
    clock = FakeClock()
    bucket = TokenBucket(rate=2, burst=2, clock=clock, sleep=clock.sleep)
    bucket.acquire()
    bucket.acquire()
    waited = bucket.acquire()
    assert waited == pytest.approx(0.5)
    assert clock.sleeps == [pytest.approx(0.5)]


def test_refill_caps_at_burst():
    clock = FakeClock()
    bucket = TokenBucket(rate=1, burst=2, clock=clock, sleep=clock.sleep)
    clock.advance(100)
    assert bucket.try_acquire()
    assert bucket.try_acquire()
    assert not bucket.try_acquire()


def test_try_acquire_does_not_sleep():
    clock = FakeClock()
    bucket = TokenBucket(rate=1, burst=1, clock=clock, sleep=clock.sleep)
    assert bucket.try_acquire()
    assert not bucket.try_acquire()
    assert clock.sleeps == []


def test_invalid_rate_and_capacity():
    with pytest.raises(ValueError):
        TokenBucket(rate=0)
    bucket = TokenBucket(rate=1, burst=1)
    with pytest.raises(ValueError):
        bucket.acquire(2)


def test_noop_limiter():
    assert NoopLimiter().acquire(100) == 0
