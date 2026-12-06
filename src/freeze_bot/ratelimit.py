"""Rate limiting used for both RPC providers and notification channels."""

from __future__ import annotations

import threading
import time
from typing import Callable


class TokenBucket:
    """Thread-safe token bucket.

    ``clock`` and ``sleep`` are injectable so tests never really sleep.  The
    bucket is intentionally conservative: one caller at a time, refill based on
    elapsed monotonic time.
    """

    def __init__(
        self,
        rate: float,
        burst: float | None = None,
        *,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        if rate <= 0:
            raise ValueError("rate must be positive")
        self.rate = float(rate)
        self.capacity = float(burst if burst is not None else max(1.0, rate))
        self._tokens = self.capacity
        self._last = float(clock())
        self._clock = clock
        self._sleep = sleep
        self._lock = threading.Lock()

    def _refill(self, now: float) -> None:
        elapsed = max(0.0, now - self._last)
        self._tokens = min(self.capacity, self._tokens + elapsed * self.rate)
        self._last = now

    def acquire(self, tokens: float = 1.0) -> float:
        """Block until ``tokens`` are available; return seconds waited."""

        if tokens > self.capacity:
            raise ValueError("tokens exceeds bucket capacity")
        waited = 0.0
        while True:
            with self._lock:
                now = float(self._clock())
                self._refill(now)
                if self._tokens >= tokens:
                    self._tokens -= tokens
                    return waited
                needed = (tokens - self._tokens) / self.rate
            # Sleep outside the lock so another thread can refill/consume.
            delay = max(needed, 0.001)
            self._sleep(delay)
            waited += delay

    def try_acquire(self, tokens: float = 1.0) -> bool:
        with self._lock:
            now = float(self._clock())
            self._refill(now)
            if self._tokens >= tokens:
                self._tokens -= tokens
                return True
            return False


class NoopLimiter:
    def acquire(self, tokens: float = 1.0) -> float:  # noqa: ARG002
        return 0.0
