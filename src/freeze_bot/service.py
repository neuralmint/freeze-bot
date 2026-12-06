"""Service loop: poll chains, queue events, drain notifications."""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Sequence

from .dispatcher import Dispatcher, DrainResult
from .health import HealthState
from .state import StateStore
from .utils import redact

LOGGER = logging.getLogger("freeze_bot.service")


@dataclass
class LoopResult:
    polls: int = 0
    events_found: int = 0
    errors: list[str] = field(default_factory=list)
    delivery: DrainResult = field(default_factory=DrainResult)


class FreezeBotService:
    def __init__(
        self,
        *,
        pollers: Sequence[Any],
        dispatcher: Dispatcher,
        store: StateStore,
        health: HealthState,
        poll_interval: float = 60.0,
        clock: Callable[[], float] = time.time,
        secrets: Sequence[str] = (),
    ) -> None:
        self.pollers = tuple(pollers)
        self.dispatcher = dispatcher
        self.store = store
        self.health = health
        self.poll_interval = poll_interval
        self.clock = clock
        self.secrets = tuple(secret for secret in secrets if secret)
        self._next_due: dict[str, float] = {}

    def run_once(
        self, now: float | None = None, *, respect_schedule: bool = False
    ) -> LoopResult:
        timestamp = self.clock() if now is None else now
        result = LoopResult()
        for poller in self.pollers:
            due = self._next_due.get(poller.name, 0.0)
            if respect_schedule and timestamp < due:
                continue
            result.polls += 1
            try:
                polls = poller.poll(timestamp)
                result.events_found += sum(item.events_found for item in polls)
            except Exception as exc:
                message = redact(f"{type(exc).__name__}: {exc}", self.secrets)
                result.errors.append(f"{poller.name}: {message}")
                LOGGER.error("poller %s failed: %s", poller.name, message)
            finally:
                self._next_due[poller.name] = timestamp + self.poll_interval
        result.delivery = self.dispatcher.drain(timestamp)
        self.health.mark_loop("; ".join(result.errors) if result.errors else None)
        return result

    def run_forever(self, stop_event: threading.Event) -> None:
        LOGGER.info(
            "starting freeze bot loop interval=%.1fs pollers=%s",
            self.poll_interval,
            [poller.name for poller in self.pollers],
        )
        while not stop_event.is_set():
            started = self.clock()
            try:
                self.run_once(started, respect_schedule=True)
            except Exception as exc:  # keep the daemon alive; health records it
                message = redact(f"{type(exc).__name__}: {exc}", self.secrets)
                LOGGER.exception("service loop failed: %s", message)
                self.health.mark_loop(message)
            elapsed = self.clock() - started
            wait = max(0.5, self.poll_interval - elapsed)
            # Wake at least once per second so SIGTERM is responsive.
            deadline = self.clock() + wait
            while not stop_event.is_set() and self.clock() < deadline:
                stop_event.wait(min(1.0, max(0.0, deadline - self.clock())))
        LOGGER.info("freeze bot loop stopped")
