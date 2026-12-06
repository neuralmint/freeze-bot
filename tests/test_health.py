from __future__ import annotations

import json
import urllib.error
import urllib.request

from freeze_bot.health import HealthServer, HealthState

from .helpers import FakeClock, make_event


def health(store, clock, stale=10):
    return HealthState(store, stale_seconds=stale, clock=clock)


def test_starting_is_not_ok(store):
    state = health(store, FakeClock(100))
    snapshot = state.snapshot()
    assert snapshot["status"] == "starting"
    assert snapshot["ok"] is False


def test_fresh_loop_is_ok(store):
    clock = FakeClock(100)
    state = health(store, clock)
    state.mark_loop()
    snapshot = state.snapshot()
    assert snapshot["ok"] is True
    assert snapshot["ready"] is True
    assert snapshot["status"] == "ok"
    assert snapshot["loop_age_seconds"] == 0


def test_stale_loop_is_unhealthy(store):
    clock = FakeClock(100)
    state = health(store, clock)
    state.mark_loop()
    clock.advance(11)
    snapshot = state.snapshot()
    assert snapshot["ok"] is False
    assert snapshot["status"] == "unhealthy"
    assert "event loop is stale" in snapshot["degraded_reasons"]


def test_loop_error_is_degraded(store):
    state = health(store, FakeClock(100))
    state.mark_loop("rpc down")
    snapshot = state.snapshot()
    assert snapshot["ok"] is True
    assert snapshot["ready"] is False
    assert snapshot["status"] == "degraded"
    assert "last loop reported errors" in snapshot["degraded_reasons"]


def test_dead_letter_is_degraded(store):
    store.record_events([make_event()], adapters=("x",), now=100)
    store.mark_failed(
        "evt-1",
        "x",
        attempts=1,
        next_attempt_at=100,
        error="bad",
        dead=True,
        now=100,
    )
    state = health(store, FakeClock(100))
    state.mark_loop()
    snapshot = state.snapshot()
    assert snapshot["status"] == "degraded"
    assert snapshot["ok"] is True
    assert snapshot["ready"] is False
    assert "dead-letter notifications exist" in snapshot["degraded_reasons"]


def test_database_error_is_503(store):
    state = health(store, FakeClock(100))
    state.mark_loop()
    store.close()
    snapshot = state.snapshot()
    assert snapshot["ok"] is False
    assert snapshot["status"] == "error"
    assert "database_error" in snapshot


def test_metrics_contains_counters(store):
    state = health(store, FakeClock(100))
    state.mark_loop()
    metrics = state.metrics()
    assert "freeze_bot_events_total 0" in metrics
    assert 'freeze_bot_outbox_notifications{status="pending"} 0' in metrics
    assert "freeze_bot_healthy 1" in metrics


def test_http_health_endpoint(store):
    clock = FakeClock(100)
    state = health(store, clock)
    server = HealthServer("127.0.0.1", 0, state)
    server.start()
    base = f"http://127.0.0.1:{server.port}"
    try:
        try:
            urllib.request.urlopen(base + "/healthz", timeout=5)
        except urllib.error.HTTPError as exc:
            try:
                assert exc.code == 503
                assert json.loads(exc.read())["status"] == "starting"
            finally:
                exc.close()
        else:
            raise AssertionError("expected 503 while starting")

        state.mark_loop()
        with urllib.request.urlopen(base + "/healthz", timeout=5) as response:
            assert response.status == 200
            payload = json.loads(response.read())
            assert payload["ok"] is True

        with urllib.request.urlopen(base + "/readyz", timeout=5) as response:
            assert response.status == 200
            assert json.loads(response.read())["ready"] is True

        with urllib.request.urlopen(base + "/metrics", timeout=5) as response:
            assert response.status == 200
            assert b"freeze_bot_healthy 1" in response.read()

        try:
            urllib.request.urlopen(base + "/nope", timeout=5)
        except urllib.error.HTTPError as exc:
            try:
                assert exc.code == 404
            finally:
                exc.close()
        else:
            raise AssertionError("expected 404")
    finally:
        server.stop()


def test_ready_false_when_source_never_succeeded(store):
    store.set_source_status("rpc:source", ok=False, error="down")
    state = health(store, FakeClock(100))
    state.mark_loop()
    snapshot = state.snapshot()
    assert snapshot["ok"] is True
    assert snapshot["ready"] is False
    assert snapshot["status"] == "degraded"
    assert "sources never succeeded" in " ".join(snapshot["degraded_reasons"])
