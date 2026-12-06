"""Shared deterministic test doubles."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Callable, Mapping

from freeze_bot.errors import HttpTransportError
from freeze_bot.http import HttpResponse
from freeze_bot.models import FreezeEvent


class FakeHttp:
    """Records requests and returns queued responses."""

    def __init__(self) -> None:
        self.requests: list[dict[str, Any]] = []
        self.responses: list[Any] = []

    def queue(self, response: HttpResponse | Exception) -> "FakeHttp":
        self.responses.append(response)
        return self

    def _next(self) -> HttpResponse:
        if not self.responses:
            return HttpResponse(200, b"{}")
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response

    def _record(self, method: str, url: str, body: Any = None, headers=None):
        self.requests.append(
            {
                "method": method,
                "url": url,
                "body": body,
                "headers": dict(headers or {}),
            }
        )

    def request(self, method, url, *, body=None, headers=None):
        self._record(method, url, body, headers)
        return self._next()

    def post_json(self, url, payload, *, headers=None):
        self._record("POST", url, payload, headers)
        return self._next()

    def get_json(self, url, *, headers=None):
        self._record("GET", url, None, headers)
        return self._next()

    def put_json(self, url, payload, *, headers=None):
        self._record("PUT", url, payload, headers)
        return self._next()


class FakeRpc:
    def __init__(self, handler: Callable[[str, list[Any]], Any]) -> None:
        self.handler = handler
        self.calls: list[tuple[str, list[Any]]] = []

    def call(self, method: str, params: list[Any] | None = None) -> Any:
        self.calls.append((method, list(params or [])))
        result = self.handler(method, list(params or []))
        if isinstance(result, Exception):
            raise result
        return result


class QueueRpc:
    """Returns queued results per method, repeating the final entry."""

    def __init__(self, responses: Mapping[str, list[Any]]) -> None:
        self.responses = {key: list(value) for key, value in responses.items()}
        self.calls: list[tuple[str, list[Any]]] = []

    def call(self, method: str, params: list[Any] | None = None) -> Any:
        self.calls.append((method, list(params or [])))
        queue = self.responses.get(method)
        if not queue:
            raise AssertionError(f"unexpected RPC method {method}")
        result = queue[0] if len(queue) == 1 else queue.pop(0)
        if isinstance(result, Exception):
            raise result
        return result


class FakeClock:
    def __init__(self, now: float = 1_700_000_000.0) -> None:
        self.now = now
        self.sleeps: list[float] = []

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds

    def advance(self, seconds: float) -> None:
        self.now += seconds


@dataclass
class RecordingAdapter:
    name: str = "recording"
    fail_times: int = 0
    calls: list[tuple[str, str]] | None = None

    def __post_init__(self) -> None:
        if self.calls is None:
            self.calls = []

    def send(self, event: FreezeEvent, text: str) -> None:
        if self.fail_times > 0:
            self.fail_times -= 1
            from freeze_bot.errors import DeliveryError

            raise DeliveryError("simulated failure")
        assert self.calls is not None
        self.calls.append((event.event_id, text))


def make_event(**overrides: Any) -> FreezeEvent:
    values: dict[str, Any] = {
        "event_id": "evt-1",
        "chain": "ethereum",
        "kind": "blacklist",
        "contract": "0xdac17f958d2ee523a2206206994597c13d831ec7",
        "tx_hash": "0x" + "ab" * 32,
        "block_number": 100,
        "log_index": 0,
        "occurred_at": "2026-12-06T00:00:00Z",
        "address": "0x" + "12" * 20,
        "symbol": "USDT",
        "decimals": 6,
        "amount_raw": 1_234_567_890,
        "extra": {},
    }
    values.update(overrides)
    return FreezeEvent(**values)


def json_response(payload: Any, status: int = 200, headers=None) -> HttpResponse:
    return HttpResponse(
        status=status,
        body=json.dumps(payload).encode(),
        headers=dict(headers or {}),
        url="",
    )


def fulfill(response: Exception | HttpResponse):
    if isinstance(response, Exception):
        raise response
    return response


__all__ = [
    "FakeClock",
    "FakeHttp",
    "FakeRpc",
    "HttpTransportError",
    "QueueRpc",
    "RecordingAdapter",
    "json_response",
    "make_event",
]
