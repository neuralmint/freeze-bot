from __future__ import annotations

import json

from freeze_bot.state import StateStore

from .helpers import make_event


def test_record_event_creates_outbox_for_each_adapter(store):
    assert store.record_events([make_event()], adapters=("console", "webhook")) == 1
    assert store.event_count() == 1
    rows = store.pending_due(now=9_999_999_999)
    assert {row["adapter"] for row in rows} == {"console", "webhook"}
    assert all(row["attempts"] == 0 for row in rows)


def test_duplicate_event_id_does_not_duplicate_outbox(store):
    event = make_event()
    assert store.record_events([event], adapters=("console",)) == 1
    assert store.record_events([event], adapters=("console",)) == 0
    assert store.event_count() == 1
    assert len(store.pending_due(now=9_999_999_999)) == 1


def test_duplicate_does_not_add_new_adapter(store):
    event = make_event()
    store.record_events([event], adapters=("console",))
    store.record_events([event], adapters=("console", "webhook"))
    assert {row["adapter"] for row in store.pending_due(now=9_999_999_999)} == {
        "console"
    }


def test_cursor_and_success_status_are_atomic(store):
    store.record_events(
        [make_event()], source="solana:program", cursor="sig-1", adapters=("console",)
    )
    assert store.get_cursor("solana:program") == "sig-1"
    source = store.health()["sources"][0]
    assert source["source"] == "solana:program"
    assert source["last_success_at"] is not None
    assert source["last_error"] is None


def test_cursor_can_be_advanced_without_events(store):
    store.record_events([], source="evm:token", cursor="100", adapters=("console",))
    assert store.get_cursor("evm:token") == "100"
    assert store.event_count() == 0


def test_restart_keeps_events_cursor_and_outbox(tmp_path):
    path = str(tmp_path / "state.sqlite3")
    first = StateStore(path)
    first.record_events(
        [make_event()], source="source", cursor="42", adapters=("webhook",)
    )
    first.close()
    second = StateStore(path)
    try:
        assert second.get_cursor("source") == "42"
        assert second.event_count() == 1
        assert len(second.pending_due(now=9_999_999_999)) == 1
        assert second.get_event("evt-1") is not None
    finally:
        second.close()


def test_get_event_roundtrips_payload(store):
    event = make_event(
        amount_raw=123456789012345678901234567890,
        extra={"nested": {"a": 1}, "list": [1, 2]},
    )
    store.record_events([event], adapters=("console",))
    loaded = store.get_event(event.event_id)
    assert loaded is not None
    assert loaded.amount_raw == event.amount_raw
    assert loaded.extra == event.extra
    assert store.get_event("missing") is None


def test_pending_due_honours_schedule_and_order(store):
    store.record_events(
        [make_event(event_id="a"), make_event(event_id="b")],
        adapters=("console",),
        now=100,
    )
    assert len(store.pending_due(now=100)) == 2
    assert len(store.pending_due(now=99)) == 0
    store.mark_failed(
        "a",
        "console",
        attempts=1,
        next_attempt_at=200,
        error="later",
        dead=False,
        now=100,
    )
    due = store.pending_due(now=150)
    assert [row["event_id"] for row in due] == ["b"]
    due = store.pending_due(now=250)
    assert [row["event_id"] for row in due] == ["b", "a"]


def test_mark_sent_updates_outbox_and_delivery_log(store):
    store.record_events([make_event()], adapters=("console",), now=100)
    store.mark_sent("evt-1", "console", now=101)
    row = store.outbox_row("evt-1", "console")
    assert row["status"] == "sent"
    assert row["attempts"] == 1
    assert row["sent_at"] == 101
    assert store.pending_due(now=200) == []
    health = store.health(now=200)
    assert health["outbox"]["sent"] == 1
    assert health["outbox"]["pending"] == 0


def test_mark_failed_retry_and_dead(store):
    store.record_events([make_event()], adapters=("console",), now=100)
    store.mark_failed(
        "evt-1",
        "console",
        attempts=1,
        next_attempt_at=102,
        error="boom",
        dead=False,
        now=100,
    )
    row = store.outbox_row("evt-1", "console")
    assert row["status"] == "pending"
    assert row["attempts"] == 1
    assert row["last_error"] == "boom"
    assert store.pending_due(now=101) == []
    assert len(store.pending_due(now=102)) == 1

    store.mark_failed(
        "evt-1",
        "console",
        attempts=12,
        next_attempt_at=102,
        error="still boom",
        dead=True,
        now=102,
    )
    row = store.outbox_row("evt-1", "console")
    assert row["status"] == "dead"
    assert store.health(now=200)["outbox"]["dead"] == 1
    assert store.pending_due(now=999) == []


def test_retry_dead_requeues(store):
    store.record_events([make_event()], adapters=("console",), now=100)
    store.mark_failed(
        "evt-1",
        "console",
        attempts=12,
        next_attempt_at=100,
        error="dead",
        dead=True,
        now=100,
    )
    assert store.retry_dead(now=200) == 1
    assert len(store.pending_due(now=200)) == 1
    assert store.outbox_row("evt-1", "console")["attempts"] == 0


def test_retry_dead_specific_event(store):
    store.record_events(
        [make_event(event_id="a"), make_event(event_id="b")],
        adapters=("console",),
        now=100,
    )
    for event_id in ("a", "b"):
        store.mark_failed(
            event_id,
            "console",
            attempts=12,
            next_attempt_at=100,
            error="dead",
            dead=True,
            now=100,
        )
    assert store.retry_dead("a", now=200) == 1
    assert store.outbox_row("a", "console")["status"] == "pending"
    assert store.outbox_row("b", "console")["status"] == "dead"


def test_source_failure_preserves_last_success(store):
    store.record_events([], source="s", cursor="1", adapters=(), now=100)
    store.set_source_status("s", ok=False, error="rpc down", now=200)
    source = store.health()["sources"][0]
    assert source["last_success_at"] == 100
    assert source["last_attempt_at"] == 200
    assert source["last_error"] == "rpc down"
    store.set_source_status("s", ok=True, now=300)
    source = store.health()["sources"][0]
    assert source["last_success_at"] == 300
    assert source["last_error"] is None


def test_health_reports_due_counts(store):
    store.record_events(
        [make_event()], adapters=("a", "b"), now=100
    )
    store.mark_sent("evt-1", "a", now=101)
    store.mark_failed(
        "evt-1",
        "b",
        attempts=1,
        next_attempt_at=50,
        error="x",
        dead=False,
        now=101,
    )
    health = store.health(now=102)
    assert health["events"] == 1
    assert health["outbox"] == {"pending": 1, "due": 1, "sent": 1, "dead": 0}


def test_payload_json_is_compact_and_stores_string_amount(store):
    store.record_events([make_event()], adapters=())
    with store._lock:
        row = store._conn.execute(
            "SELECT payload_json, amount_raw FROM events WHERE event_id='evt-1'"
        ).fetchone()
    payload = json.loads(row["payload_json"])
    assert payload["amount_raw"] == "1234567890"
    assert row["amount_raw"] == "1234567890"
