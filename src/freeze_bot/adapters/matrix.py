"""Matrix client-server API adapter.

The transaction id is deterministic per event, so a retry after an ambiguous
network failure is deduplicated by the homeserver (Matrix event idempotency).
"""

from __future__ import annotations

import hashlib
import urllib.parse

from ..errors import DeliveryError, HttpTransportError
from ..http import HttpClient
from ..models import FreezeEvent


class MatrixAdapter:
    name = "matrix"

    def __init__(
        self,
        homeserver: str,
        access_token: str,
        room_id: str,
        *,
        http: HttpClient | None = None,
    ) -> None:
        self.homeserver = homeserver.rstrip("/")
        self.access_token = access_token
        self.room_id = room_id
        self.http = http or HttpClient()

    def transaction_id(self, event: FreezeEvent) -> str:
        return hashlib.sha256(
            f"freeze-bot:{event.event_id}".encode()
        ).hexdigest()[:32]

    def send(self, event: FreezeEvent, text: str) -> None:
        room = urllib.parse.quote(self.room_id, safe="")
        txn_id = self.transaction_id(event)
        url = (
            f"{self.homeserver}/_matrix/client/v3/rooms/{room}/send/"
            f"m.room.message/{txn_id}"
        )
        try:
            response = self.http.put_json(
                url,
                {"msgtype": "m.text", "body": text},
                headers={"Authorization": f"Bearer {self.access_token}"},
            )
        except HttpTransportError as exc:
            raise DeliveryError(f"matrix transport error: {exc}") from exc
        if response.status == 429:
            retry_after = None
            try:
                payload = response.json()
                if isinstance(payload, dict) and payload.get("retry_after_ms") is not None:
                    retry_after = float(payload["retry_after_ms"]) / 1000.0
            except (ValueError, TypeError):
                retry_after = None
            raise DeliveryError("matrix rate limited (HTTP 429)", retry_after)
        if response.status < 200 or response.status >= 300:
            raise DeliveryError(
                f"matrix HTTP {response.status}: {response.text()[:300]}"
            )
        try:
            payload = response.json()
        except ValueError:
            payload = None
        if not isinstance(payload, dict) or not payload.get("event_id"):
            raise DeliveryError("matrix response missing event_id")
