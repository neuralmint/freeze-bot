"""Durable outbox dispatcher with retries, backoff and adapter isolation."""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any, Callable, Mapping, Sequence

from .adapters.base import Adapter
from .errors import DeliveryError
from .formatting import format_message
from .retry import RetryPolicy
from .state import StateStore
from .utils import redact


@dataclass
class DrainResult:
    sent: int = 0
    failed: int = 0
    dead: int = 0
    skipped: int = 0


class Dispatcher:
    def __init__(
        self,
        *,
        store: StateStore,
        adapters: Mapping[str, Adapter],
        policy: RetryPolicy,
        limiters: Mapping[str, Any] | None = None,
        dry_run: bool = False,
        batch_size: int = 100,
        max_batches: int = 10,
        clock: Callable[[], float] = time.time,
        redact_secrets: Sequence[str] = (),
    ) -> None:
        self.store = store
        self.adapters = dict(adapters)
        self.policy = policy
        self.limiters = dict(limiters or {})
        self.dry_run = dry_run
        self.batch_size = max(1, batch_size)
        self.max_batches = max(1, max_batches)
        self.clock = clock
        self.redact_secrets = tuple(secret for secret in redact_secrets if secret)

    def drain(self, now: float | None = None) -> DrainResult:
        timestamp = self.clock() if now is None else now
        result = DrainResult()
        for _ in range(self.max_batches):
            rows = self.store.pending_due(timestamp, self.batch_size)
            if not rows:
                break
            for row in rows:
                self._deliver(row, timestamp, result)
            timestamp = self.clock() if now is None else now
        return result

    def _deliver(self, row: dict[str, Any], now: float, result: DrainResult) -> None:
        event = row["event"]
        adapter_name = row["adapter"]
        adapter = self.adapters.get(adapter_name)
        if adapter is None:
            self.store.mark_failed(
                event.event_id,
                adapter_name,
                attempts=row["attempts"] + 1,
                next_attempt_at=now,
                error=f"adapter '{adapter_name}' is no longer configured",
                dead=True,
                now=now,
            )
            result.dead += 1
            return
        if self.dry_run:
            self.store.mark_sent(
                event.event_id, adapter_name, now=now, detail="dry_run"
            )
            result.skipped += 1
            return
        limiter = self.limiters.get(adapter_name)
        if limiter is not None:
            limiter.acquire()
        text = format_message(event)
        try:
            adapter.send(event, text)
        except DeliveryError as exc:
            self._fail(row, now, result, str(exc), exc.retry_after)
        except Exception as exc:  # adapter bugs must not stop the outbox
            self._fail(
                row,
                now,
                result,
                f"{type(exc).__name__}: {exc}",
                None,
            )
        else:
            self.store.mark_sent(event.event_id, adapter_name, now=now)
            result.sent += 1

    def _fail(
        self,
        row: dict[str, Any],
        now: float,
        result: DrainResult,
        error: str,
        retry_after: float | None,
    ) -> None:
        attempts = int(row["attempts"]) + 1
        safe_error = redact(error, self.redact_secrets)[:2000]
        dead = self.policy.is_dead(attempts)
        if dead:
            next_attempt = now
            result.dead += 1
        else:
            delay = self.policy.delay(attempts)
            if retry_after is not None:
                delay = max(delay, float(retry_after))
            next_attempt = now + delay
            result.failed += 1
        self.store.mark_failed(
            row["event"].event_id,
            row["adapter"],
            attempts=attempts,
            next_attempt_at=next_attempt,
            error=safe_error,
            dead=dead,
            now=now,
        )
