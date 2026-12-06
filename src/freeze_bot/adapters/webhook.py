"""Generic JSON webhook adapter with optional HMAC-SHA256 signature."""

from __future__ import annotations

import hashlib
import hmac
import json

from ..errors import DeliveryError, HttpTransportError
from ..http import HttpClient
from ..models import FreezeEvent


class WebhookAdapter:
    name = "webhook"

    def __init__(
        self, url: str, *, secret: str = "", http: HttpClient | None = None
    ) -> None:
        self.url = url
        self.secret = secret
        self.http = http or HttpClient()

    def send(self, event: FreezeEvent, text: str) -> None:
        body = json.dumps(
            {
                "version": 1,
                "text": text,
                "event": event.to_dict(),
            },
            separators=(",", ":"),
            ensure_ascii=False,
        ).encode()
        headers = {"Content-Type": "application/json"}
        if self.secret:
            digest = hmac.new(
                self.secret.encode(), body, hashlib.sha256
            ).hexdigest()
            headers["X-Freeze-Signature"] = f"sha256={digest}"
        try:
            response = self.http.request("POST", self.url, body=body, headers=headers)
        except HttpTransportError as exc:
            raise DeliveryError(f"webhook transport error: {exc}") from exc
        if response.status < 200 or response.status >= 300:
            raise DeliveryError(
                f"webhook HTTP {response.status}: {response.text()[:300]}"
            )
