"""Telegram Bot API adapter."""

from __future__ import annotations

from ..errors import DeliveryError, HttpTransportError
from ..http import HttpClient
from ..models import FreezeEvent


class TelegramAdapter:
    name = "telegram"

    def __init__(
        self,
        token: str,
        chat_id: str,
        *,
        api_base: str = "https://api.telegram.org",
        http: HttpClient | None = None,
    ) -> None:
        self.token = token
        self.chat_id = chat_id
        self.api_base = api_base.rstrip("/")
        self.http = http or HttpClient()

    def send(self, event: FreezeEvent, text: str) -> None:
        # Telegram accepts plain text without escaping ambiguity.
        url = f"{self.api_base}/bot{self.token}/sendMessage"
        try:
            response = self.http.post_json(
                url,
                {
                    "chat_id": self.chat_id,
                    "text": text,
                    "disable_web_page_preview": True,
                },
            )
        except HttpTransportError as exc:
            raise DeliveryError(f"telegram transport error: {exc}") from exc
        try:
            payload = response.json()
        except ValueError:
            payload = {}
        if response.status == 429:
            retry_after = None
            params = payload.get("parameters") if isinstance(payload, dict) else None
            if isinstance(params, dict) and params.get("retry_after") is not None:
                try:
                    retry_after = float(params["retry_after"])
                except (TypeError, ValueError):
                    retry_after = None
            raise DeliveryError("telegram rate limited (HTTP 429)", retry_after)
        if response.status < 200 or response.status >= 300 or not (
            isinstance(payload, dict) and payload.get("ok") is True
        ):
            description = ""
            if isinstance(payload, dict):
                description = str(payload.get("description") or "")
            raise DeliveryError(
                f"telegram HTTP {response.status}: {description[:300]}"
            )
