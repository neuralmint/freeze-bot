"""Nostr kind-1 adapter.

Events are signed with BIP-340 and published to every configured relay; the
notification is considered delivered when at least one relay acknowledges it.
Relay rejections and timeouts are reported so the outbox can retry.
"""

from __future__ import annotations

import asyncio
import json
import time
from typing import Any, Callable, Protocol, Sequence
from urllib.parse import urlparse

from ..errors import DeliveryError
from ..models import FreezeEvent
from ..nostr_crypto import build_event, parse_secret_key
from ..ratelimit import NoopLimiter


class NostrTransport(Protocol):
    def publish(self, relay: str, event: dict[str, Any], timeout: float) -> None: ...


class WebSocketRelayTransport:
    """Synchronous facade over ``websockets`` for one relay."""

    def publish(self, relay: str, event: dict[str, Any], timeout: float) -> None:
        try:
            import websockets  # type: ignore
        except ImportError as exc:  # pragma: no cover - dependency guard
            raise DeliveryError(
                "Nostr requires the 'websockets' package (install .[nostr])"
            ) from exc
        try:
            asyncio.run(self._publish(websockets, relay, event, timeout))
        except DeliveryError:
            raise
        except Exception as exc:
            raise DeliveryError(
                f"nostr relay error ({urlparse(relay).netloc}): {type(exc).__name__}"
            ) from exc

    @staticmethod
    async def _publish(
        websockets: Any, relay: str, event: dict[str, Any], timeout: float
    ) -> None:
        async with websockets.connect(
            relay, open_timeout=timeout, close_timeout=2
        ) as socket:
            await socket.send(json.dumps(["EVENT", event], separators=(",", ":")))
            while True:
                raw = await asyncio.wait_for(socket.recv(), timeout=timeout)
                message = json.loads(raw)
                if not isinstance(message, list) or not message:
                    continue
                if message[0] == "OK" and len(message) >= 3 and message[1] == event["id"]:
                    if message[2] is True:
                        return
                    reason = message[3] if len(message) > 3 else "rejected"
                    raise DeliveryError(f"nostr relay rejected event: {reason}")
                if message[0] == "NOTICE" and len(message) > 1:
                    raise DeliveryError(f"nostr relay notice: {message[1]}")


class NostrAdapter:
    name = "nostr"

    def __init__(
        self,
        private_key: str,
        relays: Sequence[str],
        *,
        timeout: float = 10.0,
        transport: NostrTransport | None = None,
        limiter: Any = None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.secret_key = parse_secret_key(private_key)
        self.relays = tuple(relays)
        if not self.relays:
            raise ValueError("at least one Nostr relay is required")
        for relay in self.relays:
            parsed = urlparse(relay)
            if parsed.scheme not in ("ws", "wss") or not parsed.netloc:
                raise ValueError(f"invalid Nostr relay URL: {relay}")
        self.timeout = timeout
        self.transport = transport or WebSocketRelayTransport()
        self.limiter = limiter or NoopLimiter()
        self.clock = clock

    def build_event(self, text: str) -> dict[str, Any]:
        return build_event(
            text,
            self.secret_key,
            created_at=int(self.clock()),
            kind=1,
            tags=[],
        )

    def send(self, event: FreezeEvent, text: str) -> None:
        nostr_event = self.build_event(text)
        successes = 0
        errors: list[str] = []
        for relay in self.relays:
            self.limiter.acquire()
            try:
                self.transport.publish(relay, nostr_event, self.timeout)
                successes += 1
            except DeliveryError as exc:
                errors.append(str(exc))
            except Exception as exc:
                errors.append(
                    f"{urlparse(relay).netloc}: {type(exc).__name__}"
                )
        if successes == 0:
            raise DeliveryError(
                "nostr delivery failed on all relays: " + "; ".join(errors)[:500]
            )
