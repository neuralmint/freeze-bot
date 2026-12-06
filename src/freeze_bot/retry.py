"""Retry/backoff policy for the durable delivery outbox."""

from __future__ import annotations

import random
from dataclasses import dataclass
from typing import Callable


@dataclass(frozen=True)
class RetryPolicy:
    base_seconds: float = 2.0
    cap_seconds: float = 300.0
    max_attempts: int = 12
    jitter_ratio: float = 0.20
    random: Callable[[], float] = random.random

    def delay(self, attempt: int) -> float:
        """Delay after the ``attempt``-th consecutive failure (1-based)."""

        if attempt < 1:
            attempt = 1
        raw = min(self.cap_seconds, self.base_seconds * (2 ** (attempt - 1)))
        if self.jitter_ratio:
            # Symmetric jitter, never below zero.
            raw *= 1.0 + (self.random() * 2.0 - 1.0) * self.jitter_ratio
        return max(0.0, min(self.cap_seconds, raw))

    def is_dead(self, attempts: int) -> bool:
        return self.max_attempts > 0 and attempts >= self.max_attempts
