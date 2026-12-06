from __future__ import annotations

import threading

from freeze_bot.dispatcher import Dispatcher
from freeze_bot.errors import DeliveryError
from freeze_bot.health import HealthState
from freeze_bot.models import PollResult
from freeze_bot.retry import RetryPolicy
from freeze_bot.service import FreezeBotService

from .helpers import FakeClock, RecordingAdapter, make_event


class FakePoller:
    def __init__(self, store, name="fake", fail=False, event_id="evt-1"):
        self.store = store
        self.name = name
        self.fail = fail
        self.event_id = event_id
        self.calls = 0

    def poll(self, now):
        self.calls += 1
        if self.fail:
            raise RuntimeError("poller down")
        event = make_event(event_id=self.event_id)
        self.store.record_events(
            [event],
            source=self.name,
            cursor=str(now),
            adapters=("sink",),
            now=now,
        )
        return [
            PollResult(
                source=self.name,
                events_found=1,
                cursor=str(now),
                has_more=False,
            )
        ]


class NeverAdapter:
    name = "sink"

    def send(self, event, text):
        raise DeliveryError("down")


def build(store, pollers, adapter=None, clock=None):
    clock = clock or FakeClock(100)
    adapter = adapter or RecordingAdapter(name="sink")
    dispatcher = Dispatcher(
        store=store,
        adapters={"sink": adapter},
        policy=RetryPolicy(base_seconds=10, cap_seconds=100, max_attempts=3, jitter_ratio=0),
        clock=clock,
    )
    health = HealthState(store, stale_seconds=300, clock=clock)
    service = FreezeBotService(
        pollers=pollers,
        dispatcher=dispatcher,
        store=store,
        health=health,
        poll_interval=60,
        clock=clock,
    )
    return service, adapter, health


def test_run_once_polls_and_delivers(store):
    poller = FakePoller(store)
    service, adapter, health = build(store, [poller])
    result = service.run_once(now=100)
    assert result.polls == 1
    assert result.events_found == 1
    assert result.delivery.sent == 1
    assert adapter.calls and adapter.calls[0][0] == "evt-1"
    assert health.snapshot()["ok"] is True


def test_second_loop_does_not_duplicate(store):
    poller = FakePoller(store)
    service, adapter, _ = build(store, [poller])
    service.run_once(now=100, respect_schedule=True)
    service.run_once(now=200, respect_schedule=True)
    assert store.event_count() == 1
    assert len(adapter.calls) == 1


def test_schedule_respected(store):
    poller = FakePoller(store)
    service, _, _ = build(store, [poller])
    service.run_once(now=100, respect_schedule=True)
    result = service.run_once(now=101, respect_schedule=True)
    assert result.polls == 0
    result = service.run_once(now=160, respect_schedule=True)
    assert result.polls == 1


def test_poller_failure_is_isolated(store):
    good = FakePoller(store, name="good", event_id="good-event")
    bad = FakePoller(store, name="bad", fail=True)
    service, adapter, health = build(store, [good, bad])
    result = service.run_once(now=100)
    assert result.polls == 2
    assert result.events_found == 1
    assert result.errors and "bad" in result.errors[0]
    assert adapter.calls
    snapshot = health.snapshot()
    assert snapshot["status"] == "degraded"
    assert snapshot["last_loop_error"]


def test_delivery_failure_is_not_a_poll_error(store):
    poller = FakePoller(store)
    service, _, _ = build(store, [poller], adapter=NeverAdapter())
    result = service.run_once(now=100)
    assert result.errors == []
    row = store.outbox_row("evt-1", "sink")
    assert row["status"] == "pending"
    assert row["attempts"] == 1


def test_run_forever_stops_immediately_when_asked(store):
    poller = FakePoller(store)
    service, _, _ = build(store, [poller])
    stop = threading.Event()
    stop.set()
    service.run_forever(stop)
    assert poller.calls == 0


def test_run_forever_survives_one_loop_exception(store, monkeypatch):
    service, _, health = build(store, [FakePoller(store)])
    calls = {"n": 0}

    def flaky(now, respect_schedule=False):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("db hiccup")
        service._stop_for_test = True

    service.run_once = flaky
    stop = threading.Event()

    def stopper():
        while calls["n"] == 0:
            pass
        stop.set()

    thread = threading.Thread(target=stopper, daemon=True)
    thread.start()
    service.run_forever(stop)
    assert calls["n"] >= 1
    assert health.snapshot()["last_loop_error"]
