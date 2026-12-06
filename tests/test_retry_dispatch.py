from __future__ import annotations

from freeze_bot.adapters.mastodon import MastodonAdapter
from freeze_bot.dispatcher import Dispatcher
from freeze_bot.errors import DeliveryError
from freeze_bot.retry import RetryPolicy

from .helpers import FakeClock, FakeHttp, RecordingAdapter, json_response, make_event


class NeverSucceeds:
    name = "bad"

    def __init__(self, message="nope", retry_after=None):
        self.message = message
        self.retry_after = retry_after
        self.calls = 0

    def send(self, event, text):
        self.calls += 1
        raise DeliveryError(self.message, self.retry_after)


class GenericFailure:
    name = "generic"

    def send(self, event, text):
        raise RuntimeError("unexpected bug")


def policy(**overrides):
    values = dict(
        base_seconds=10,
        cap_seconds=100,
        max_attempts=3,
        jitter_ratio=0,
    )
    values.update(overrides)
    return RetryPolicy(**values)


def test_backoff_schedule_and_cap():
    p = policy()
    assert p.delay(1) == 10
    assert p.delay(2) == 20
    assert p.delay(3) == 40
    assert p.delay(10) == 100


def test_backoff_jitter_bounds():
    low = RetryPolicy(base_seconds=10, cap_seconds=100, jitter_ratio=0.2, random=lambda: 0)
    high = RetryPolicy(base_seconds=10, cap_seconds=100, jitter_ratio=0.2, random=lambda: 1)
    assert low.delay(1) == 8
    assert high.delay(1) == 12


def test_backoff_attempt_zero_treated_as_one():
    assert policy().delay(0) == 10


def test_dead_threshold():
    p = policy()
    assert not p.is_dead(2)
    assert p.is_dead(3)
    zero = policy(max_attempts=0)
    assert not zero.is_dead(1000)


def test_dispatcher_failure_then_retry_success(store):
    clock = FakeClock(100)
    adapter = RecordingAdapter(name="sink", fail_times=1)
    store.record_events([make_event()], adapters=("sink",), now=100)
    dispatcher = Dispatcher(
        store=store,
        adapters={"sink": adapter},
        policy=policy(),
        clock=clock,
    )
    result = dispatcher.drain(now=100)
    assert result.failed == 1
    row = store.outbox_row("evt-1", "sink")
    assert row["attempts"] == 1
    assert row["next_attempt_at"] == 110
    assert len(store.pending_due(now=109)) == 0

    result = dispatcher.drain(now=110)
    assert result.sent == 1
    assert store.outbox_row("evt-1", "sink")["status"] == "sent"
    assert adapter.calls and adapter.calls[0][0] == "evt-1"


def test_dispatcher_marks_dead_at_max_attempts(store):
    clock = FakeClock(100)
    adapter = NeverSucceeds()
    store.record_events([make_event()], adapters=("bad",), now=100)
    dispatcher = Dispatcher(
        store=store,
        adapters={"bad": adapter},
        policy=policy(max_attempts=3),
        clock=clock,
    )
    now = 100
    for expected in (1, 2, 3):
        dispatcher.drain(now=now)
        row = store.outbox_row("evt-1", "bad")
        assert row["attempts"] == expected
        if expected < 3:
            now = row["next_attempt_at"]
    row = store.outbox_row("evt-1", "bad")
    assert row["status"] == "dead"
    assert adapter.calls == 3
    assert store.health(now=1000)["outbox"]["dead"] == 1


def test_dispatcher_unconfigured_adapter_dead_letters(store):
    store.record_events([make_event()], adapters=("removed",), now=100)
    dispatcher = Dispatcher(
        store=store,
        adapters={},
        policy=policy(),
        clock=FakeClock(100),
    )
    result = dispatcher.drain(now=100)
    assert result.dead == 1
    row = store.outbox_row("evt-1", "removed")
    assert row["status"] == "dead"
    assert "no longer configured" in row["last_error"]


def test_dispatcher_isolates_adapters(store):
    good = RecordingAdapter(name="good")
    store.record_events([make_event()], adapters=("good", "bad"), now=100)
    dispatcher = Dispatcher(
        store=store,
        adapters={"good": good, "bad": NeverSucceeds()},
        policy=policy(),
        clock=FakeClock(100),
    )
    result = dispatcher.drain(now=100)
    assert result.sent == 1
    assert result.failed == 1
    assert store.outbox_row("evt-1", "good")["status"] == "sent"
    assert store.outbox_row("evt-1", "bad")["status"] == "pending"


def test_dispatcher_honours_retry_after(store):
    store.record_events([make_event()], adapters=("bad",), now=100)
    dispatcher = Dispatcher(
        store=store,
        adapters={"bad": NeverSucceeds(retry_after=500)},
        policy=policy(cap_seconds=100),
        clock=FakeClock(100),
    )
    dispatcher.drain(now=100)
    assert store.outbox_row("evt-1", "bad")["next_attempt_at"] == 600


def test_dispatcher_generic_exception_is_contained(store):
    store.record_events([make_event()], adapters=("generic",), now=100)
    dispatcher = Dispatcher(
        store=store,
        adapters={"generic": GenericFailure()},
        policy=policy(),
        clock=FakeClock(100),
    )
    result = dispatcher.drain(now=100)
    assert result.failed == 1
    assert "RuntimeError" in store.outbox_row("evt-1", "generic")["last_error"]


def test_dispatcher_dry_run_never_calls_adapter(store):
    adapter = NeverSucceeds()
    store.record_events([make_event()], adapters=("bad",), now=100)
    dispatcher = Dispatcher(
        store=store,
        adapters={"bad": adapter},
        policy=policy(),
        dry_run=True,
        clock=FakeClock(100),
    )
    result = dispatcher.drain(now=100)
    assert result.skipped == 1
    assert adapter.calls == 0
    assert store.outbox_row("evt-1", "bad")["status"] == "sent"


def test_dispatcher_redacts_secrets(store):
    secret = "super-secret-token"
    store.record_events([make_event()], adapters=("bad",), now=100)
    dispatcher = Dispatcher(
        store=store,
        adapters={"bad": NeverSucceeds(message=f"failed with {secret}")},
        policy=policy(),
        clock=FakeClock(100),
        redact_secrets=(secret,),
    )
    dispatcher.drain(now=100)
    assert secret not in store.outbox_row("evt-1", "bad")["last_error"]
    assert "[REDACTED]" in store.outbox_row("evt-1", "bad")["last_error"]


def test_dispatcher_uses_rate_limiter(store):
    class Limiter:
        def __init__(self):
            self.calls = 0

        def acquire(self, tokens=1.0):
            self.calls += 1

    limiter = Limiter()
    store.record_events([make_event()], adapters=("good",), now=100)
    dispatcher = Dispatcher(
        store=store,
        adapters={"good": RecordingAdapter(name="good")},
        policy=policy(),
        limiters={"good": limiter},
        clock=FakeClock(100),
    )
    dispatcher.drain(now=100)
    assert limiter.calls == 1


def test_dispatcher_drains_multiple_batches(store):
    events = [make_event(event_id=f"e{i}") for i in range(5)]
    store.record_events(events, adapters=("good",), now=100)
    adapter = RecordingAdapter(name="good")
    dispatcher = Dispatcher(
        store=store,
        adapters={"good": adapter},
        policy=policy(),
        batch_size=2,
        max_batches=10,
        clock=FakeClock(100),
    )
    result = dispatcher.drain(now=100)
    assert result.sent == 5
    assert len(adapter.calls) == 5


def test_mastodon_retry_after_5xx_uses_backoff_and_same_key(store):
    http = FakeHttp()
    http.queue(json_response({"error": "down"}, status=500))
    http.queue(json_response({"id": "42"}, status=200))
    adapter = MastodonAdapter("https://mastodon.test", "token", http=http)
    store.record_events([make_event()], adapters=("mastodon",), now=100)
    dispatcher = Dispatcher(
        store=store,
        adapters={"mastodon": adapter},
        policy=policy(),
        clock=FakeClock(100),
    )
    result = dispatcher.drain(now=100)
    assert result.failed == 1
    row = store.outbox_row("evt-1", "mastodon")
    assert row["attempts"] == 1
    assert row["next_attempt_at"] == 110

    result = dispatcher.drain(now=110)
    assert result.sent == 1
    assert store.outbox_row("evt-1", "mastodon")["status"] == "sent"
    assert len(http.requests) == 2
    keys = [request["headers"]["Idempotency-Key"] for request in http.requests]
    assert keys[0] == keys[1]
