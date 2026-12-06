"""Notification adapter interface and factory."""

from __future__ import annotations

from typing import Any, Mapping, Protocol

from ..config import AdapterConfig
from ..models import FreezeEvent


class Adapter(Protocol):
    name: str

    def send(self, event: FreezeEvent, text: str) -> None: ...


def build_adapters(
    config: AdapterConfig,
    *,
    http: Any = None,
    nostr_transport: Any = None,
) -> dict[str, Adapter]:
    from .console import ConsoleAdapter
    from .mastodon import MastodonAdapter
    from .matrix import MatrixAdapter
    from .nostr import NostrAdapter
    from .telegram import TelegramAdapter
    from .twitter import TwitterAdapter
    from .webhook import WebhookAdapter

    adapters: dict[str, Adapter] = {}
    if config.console:
        adapters["console"] = ConsoleAdapter()
    if config.webhook.enabled:
        adapters["webhook"] = WebhookAdapter(
            config.webhook.url, secret=config.webhook.secret, http=http
        )
    if config.telegram.enabled:
        adapters["telegram"] = TelegramAdapter(
            config.telegram.token,
            config.telegram.chat_id,
            api_base=config.telegram.api_base,
            http=http,
        )
    if config.matrix.enabled:
        adapters["matrix"] = MatrixAdapter(
            config.matrix.homeserver,
            config.matrix.access_token,
            config.matrix.room_id,
            http=http,
        )
    if config.nostr.enabled:
        adapters["nostr"] = NostrAdapter(
            config.nostr.private_key,
            config.nostr.relays,
            timeout=config.nostr.timeout,
            transport=nostr_transport,
        )
    if config.mastodon.enabled:
        adapters["mastodon"] = MastodonAdapter(
            config.mastodon.instance_url,
            config.mastodon.access_token,
            visibility=config.mastodon.visibility,
            http=http,
        )
    if config.twitter.enabled:
        adapters["twitter"] = TwitterAdapter(
            config.twitter.api_key,
            config.twitter.api_secret,
            config.twitter.access_token,
            config.twitter.access_token_secret,
            http=http,
        )
    return adapters


def adapter_names(adapters: Mapping[str, Adapter]) -> tuple[str, ...]:
    return tuple(adapters.keys())
