from __future__ import annotations

import asyncio
import json

import pytest

from freeze_bot.adapters.nostr import NostrAdapter, WebSocketRelayTransport
from freeze_bot.errors import DeliveryError


class FakeSocket:
    def __init__(self, replies):
        self.replies = list(replies)
        self.sent = []

    async def send(self, payload):
        self.sent.append(payload)

    async def recv(self):
        if not self.replies:
            await asyncio.sleep(0)
            raise TimeoutError("no reply")
        return self.replies.pop(0)

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False


class FakeWebsockets:
    def __init__(self, replies):
        self.socket = FakeSocket(replies)
        self.calls = []

    def connect(self, relay, **kwargs):
        self.calls.append((relay, kwargs))
        return self.socket


def test_websocket_transport_success():
    event = {"id": "abc"}
    websockets = FakeWebsockets([json.dumps(["OK", "abc", True, ""])])
    transport = WebSocketRelayTransport()
    asyncio.run(
        transport._publish(websockets, "wss://relay", event, 5)
    )
    sent = json.loads(websockets.socket.sent[0])
    assert sent == ["EVENT", event]
    assert websockets.calls[0][1]["open_timeout"] == 5


def test_websocket_transport_ignores_unrelated_messages():
    websockets = FakeWebsockets(
        [
            json.dumps({}),
            json.dumps(["OK", "other", True, ""]),
            json.dumps(["OK", "abc", True, ""]),
        ]
    )
    asyncio.run(
        WebSocketRelayTransport()._publish(websockets, "wss://r", {"id": "abc"}, 1)
    )


def test_websocket_transport_rejection():
    websockets = FakeWebsockets([json.dumps(["OK", "abc", False, "blocked"])])
    with pytest.raises(DeliveryError) as info:
        asyncio.run(
            WebSocketRelayTransport()._publish(websockets, "wss://r", {"id": "abc"}, 1)
        )
    assert "blocked" in str(info.value)


def test_websocket_transport_notice():
    websockets = FakeWebsockets([json.dumps(["NOTICE", "rate limited"])])
    with pytest.raises(DeliveryError) as info:
        asyncio.run(
            WebSocketRelayTransport()._publish(websockets, "wss://r", {"id": "abc"}, 1)
        )
    assert "rate limited" in str(info.value)


def test_websocket_transport_wraps_exceptions(monkeypatch):
    import websockets

    def fail(relay, **kwargs):
        raise OSError("network down")

    monkeypatch.setattr(websockets, "connect", fail)
    with pytest.raises(DeliveryError) as info:
        WebSocketRelayTransport().publish("wss://relay", {"id": "x"}, 1)
    assert "network down" not in str(info.value)
    assert "OSError" in str(info.value)


def test_nostr_adapter_rejects_invalid_key():
    with pytest.raises(ValueError):
        NostrAdapter("not-a-key", ["wss://relay"])


def test_nostr_adapter_requires_relay():
    with pytest.raises(ValueError):
        NostrAdapter("01".zfill(64), [])


def test_nostr_adapter_handles_non_delivery_exception():
    class BrokenTransport:
        def publish(self, relay, event, timeout):
            raise RuntimeError("boom")

    adapter = NostrAdapter(
        "01".zfill(64), ["wss://relay"], transport=BrokenTransport()
    )
    from .helpers import make_event

    with pytest.raises(DeliveryError) as info:
        adapter.send(make_event(), "x")
    assert "RuntimeError" in str(info.value)
