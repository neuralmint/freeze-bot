"""Mastodon status adapter.

Posts to ``POST /api/v1/statuses`` with a user access token.  A deterministic
``Idempotency-Key`` per event lets Mastodon collapse a retry after an ambiguous
network failure instead of creating a duplicate status.
"""

from __future__ import annotations

import hashlib

from ..errors import DeliveryError, HttpTransportError
from ..http import HttpClient
from ..models import FreezeEvent

ALLOWED_VISIBILITIES = ("public", "unlisted", "private", "direct")


class MastodonAdapter:
    name = "mastodon"

    def __init__(
        self,
        instance_url: str,
        access_token: str,
        *,
        visibility: str = "public",
        http: HttpClient | None = None,
    ) -> None:
        self.instance_url = instance_url.rstrip("/")
        self.access_token = access_token
        if visibility not in ALLOWED_VISIBILITIES:
            raise ValueError(f"invalid Mastodon visibility: {visibility}")
        self.visibility = visibility
        self.http = http or HttpClient()

    def idempotency_key(self, event: FreezeEvent) -> str:
        return hashlib.sha256(
            f"freeze-bot:mastodon:{event.event_id}".encode()
        ).hexdigest()

    def send(self, event: FreezeEvent, text: str) -> None:
        url = f"{self.instance_url}/api/v1/statuses"
        headers = {
            "Authorization": f"Bearer {self.access_token}",
            "Idempotency-Key": self.idempotency_key(event),
        }
        try:
            response = self.http.post_json(
                url,
                {"status": text, "visibility": self.visibility},
                headers=headers,
            )
        except HttpTransportError as exc:
            raise DeliveryError(f"mastodon transport error: {exc}") from exc

        if response.status == 429:
            retry_after = None
            for name in ("Retry-After", "retry-after"):
                raw = response.headers.get(name)
                if raw:
                    try:
                        retry_after = float(raw)
                    except (TypeError, ValueError):
                        retry_after = None
                    break
            raise DeliveryError("mastodon rate limited (HTTP 429)", retry_after)
        if response.status == 401:
            raise DeliveryError("mastodon authentication failed (HTTP 401)")
        if response.status >= 500:
            raise DeliveryError(
                f"mastodon server error (HTTP {response.status}): "
                f"{response.text()[:300]}"
            )
        if response.status < 200 or response.status >= 300:
            raise DeliveryError(
                f"mastodon HTTP {response.status}: {response.text()[:300]}"
            )
        try:
            payload = response.json()
        except ValueError as exc:
            raise DeliveryError("mastodon returned invalid JSON") from exc
        if not isinstance(payload, dict) or not payload.get("id"):
            raise DeliveryError("mastodon response missing status id")
