from __future__ import annotations

import base64
import hashlib
import hmac
import json
import urllib.parse

import pytest

from freeze_bot.adapters.console import ConsoleAdapter
from freeze_bot.adapters.mastodon import MastodonAdapter
from freeze_bot.adapters.matrix import MatrixAdapter
from freeze_bot.adapters.nostr import NostrAdapter
from freeze_bot.adapters.telegram import TelegramAdapter
from freeze_bot.adapters.twitter import TwitterAdapter
from freeze_bot.adapters.webhook import WebhookAdapter
from freeze_bot.errors import DeliveryError, HttpTransportError
from freeze_bot.nostr_crypto import schnorr_verify

from .helpers import FakeHttp, json_response, make_event


def test_webhook_payload_and_signature():
    http = FakeHttp().queue(json_response({"ok": True}))
    adapter = WebhookAdapter("https://example.test/hook", secret="s3cret", http=http)
    adapter.send(make_event(), "hello world")
    request = http.requests[0]
    assert request["method"] == "POST"
    payload = json.loads(request["body"])
    assert payload["text"] == "hello world"
    assert payload["event"]["event_id"] == "evt-1"
    expected = hmac.new(b"s3cret", request["body"], hashlib.sha256).hexdigest()
    assert request["headers"]["X-Freeze-Signature"] == f"sha256={expected}"


def test_webhook_without_secret_has_no_signature():
    http = FakeHttp().queue(json_response({}))
    WebhookAdapter("https://example.test/hook", http=http).send(make_event(), "x")
    assert "X-Freeze-Signature" not in http.requests[0]["headers"]


def test_webhook_non_2xx_fails():
    http = FakeHttp().queue(json_response({"error": "no"}, status=500))
    with pytest.raises(DeliveryError) as info:
        WebhookAdapter("https://example.test/hook", http=http).send(make_event(), "x")
    assert "500" in str(info.value)


def test_webhook_transport_failure():
    http = FakeHttp().queue(HttpTransportError("connection refused"))
    with pytest.raises(DeliveryError):
        WebhookAdapter("https://example.test/hook", http=http).send(make_event(), "x")


def test_telegram_success():
    http = FakeHttp().queue(json_response({"ok": True, "result": {"message_id": 1}}))
    adapter = TelegramAdapter("123:token", "-100123", http=http)
    adapter.send(make_event(), "hello")
    request = http.requests[0]
    assert request["url"] == "https://api.telegram.org/bot123:token/sendMessage"
    assert request["body"]["chat_id"] == "-100123"
    assert request["body"]["text"] == "hello"
    assert request["body"]["disable_web_page_preview"] is True


def test_telegram_429_retry_after():
    http = FakeHttp().queue(
        json_response({"ok": False, "parameters": {"retry_after": 17}}, status=429)
    )
    with pytest.raises(DeliveryError) as info:
        TelegramAdapter("token", "chat", http=http).send(make_event(), "x")
    assert info.value.retry_after == 17


def test_telegram_error_does_not_leak_token():
    http = FakeHttp().queue(
        json_response({"ok": False, "description": "chat not found"}, status=400)
    )
    with pytest.raises(DeliveryError) as info:
        TelegramAdapter("supersecret:tok", "chat", http=http).send(make_event(), "x")
    message = str(info.value)
    assert "chat not found" in message
    assert "supersecret" not in message


def test_telegram_transport_failure():
    http = FakeHttp().queue(HttpTransportError("timeout"))
    with pytest.raises(DeliveryError):
        TelegramAdapter("token", "chat", http=http).send(make_event(), "x")


def test_matrix_success_and_idempotent_txn_id():
    http = FakeHttp()
    http.queue(json_response({"event_id": "$event"}))
    adapter = MatrixAdapter(
        "https://matrix.test", "access-token", "!room:server", http=http
    )
    adapter.send(make_event(), "hello")
    request = http.requests[0]
    assert "%21room%3Aserver" in request["url"]
    assert request["method"] == "PUT"
    assert request["headers"]["Authorization"] == "Bearer access-token"
    assert request["body"] == {"msgtype": "m.text", "body": "hello"}
    txn1 = adapter.transaction_id(make_event())
    txn2 = adapter.transaction_id(make_event())
    assert txn1 == txn2
    assert txn1 in request["url"]


def test_matrix_429_retry_after():
    http = FakeHttp().queue(json_response({"retry_after_ms": 1500}, status=429))
    with pytest.raises(DeliveryError) as info:
        MatrixAdapter("https://m", "t", "!r:s", http=http).send(make_event(), "x")
    assert info.value.retry_after == 1.5


def test_matrix_missing_event_id_fails():
    http = FakeHttp().queue(json_response({}))
    with pytest.raises(DeliveryError):
        MatrixAdapter("https://m", "t", "!r:s", http=http).send(make_event(), "x")


def parse_oauth_header(header: str) -> dict[str, str]:
    assert header.startswith("OAuth ")
    values = {}
    for part in header[6:].split(", "):
        key, value = part.split("=", 1)
        values[key] = urllib.parse.unquote(value.strip('"'))
    return values


def test_twitter_oauth_signature_is_valid():
    http = FakeHttp().queue(json_response({"data": {"id": "1"}}, status=201))
    adapter = TwitterAdapter(
        "consumer",
        "consumer-secret",
        "access",
        "access-secret",
        http=http,
        nonce_factory=lambda: "fixednonce",
        timestamp_factory=lambda: 1_700_000_000,
    )
    adapter.send(make_event(), "hello $XMR")
    request = http.requests[0]
    assert request["url"] == "https://api.twitter.com/2/tweets"
    assert request["body"] == {"text": "hello $XMR"}
    oauth = parse_oauth_header(request["headers"]["Authorization"])
    signature = oauth.pop("oauth_signature")
    assert oauth["oauth_nonce"] == "fixednonce"
    assert oauth["oauth_timestamp"] == "1700000000"
    assert oauth["oauth_consumer_key"] == "consumer"
    parameter_string = "&".join(
        f"{urllib.parse.quote(key, safe='-._~')}={urllib.parse.quote(oauth[key], safe='-._~')}"
        for key in sorted(oauth)
    )
    base = "&".join(
        [
            "POST",
            urllib.parse.quote("https://api.twitter.com/2/tweets", safe="-._~"),
            urllib.parse.quote(parameter_string, safe="-._~"),
        ]
    )
    key = b"consumer-secret&access-secret"
    expected = base64.b64encode(
        hmac.new(key, base.encode(), hashlib.sha1).digest()
    ).decode()
    assert signature == expected


def test_twitter_rejects_overlong_text_before_http():
    http = FakeHttp()
    adapter = TwitterAdapter("a", "b", "c", "d", http=http)
    with pytest.raises(DeliveryError):
        adapter.send(make_event(), "x" * 281)
    assert http.requests == []


def test_twitter_429_uses_rate_limit_reset():
    http = FakeHttp().queue(
        json_response({}, status=429, headers={"x-rate-limit-reset": "1000"})
    )
    adapter = TwitterAdapter(
        "a", "b", "c", "d", http=http, clock=lambda: 900
    )
    with pytest.raises(DeliveryError) as info:
        adapter.send(make_event(), "x")
    assert info.value.retry_after == 100


def test_twitter_http_error():
    http = FakeHttp().queue(json_response({"title": "unauthorized"}, status=401))
    adapter = TwitterAdapter("a", "b", "c", "d", http=http)
    with pytest.raises(DeliveryError) as info:
        adapter.send(make_event(), "x")
    assert "401" in str(info.value)



def test_mastodon_success_and_idempotency_key():
    http = FakeHttp().queue(json_response({"id": "123", "url": "https://m/@x/1"}))
    adapter = MastodonAdapter(
        "https://mastodon.test/", "token", visibility="unlisted", http=http
    )
    adapter.send(make_event(), "hello mastodon")
    request = http.requests[0]
    assert request["url"] == "https://mastodon.test/api/v1/statuses"
    assert request["method"] == "POST"
    assert request["headers"]["Authorization"] == "Bearer token"
    assert request["headers"]["Idempotency-Key"] == adapter.idempotency_key(
        make_event()
    )
    assert request["body"] == {"status": "hello mastodon", "visibility": "unlisted"}


def test_mastodon_idempotency_key_is_stable_and_event_specific():
    adapter = MastodonAdapter("https://m", "t", http=FakeHttp())
    assert adapter.idempotency_key(make_event()) == adapter.idempotency_key(
        make_event()
    )
    assert adapter.idempotency_key(make_event()) != adapter.idempotency_key(
        make_event(event_id="evt-2")
    )


def test_mastodon_auth_failure_does_not_leak_token():
    http = FakeHttp().queue(json_response({"error": "unauthorized"}, status=401))
    with pytest.raises(DeliveryError) as info:
        MastodonAdapter("https://m", "super-secret-token", http=http).send(
            make_event(), "x"
        )
    assert "401" in str(info.value)
    assert "super-secret-token" not in str(info.value)


def test_mastodon_rate_limit_retry_after():
    http = FakeHttp().queue(
        json_response({"error": "rate limited"}, status=429, headers={"Retry-After": "12"})
    )
    with pytest.raises(DeliveryError) as info:
        MastodonAdapter("https://m", "t", http=http).send(make_event(), "x")
    assert info.value.retry_after == 12


def test_mastodon_server_error():
    http = FakeHttp().queue(json_response({"error": "down"}, status=503))
    with pytest.raises(DeliveryError) as info:
        MastodonAdapter("https://m", "t", http=http).send(make_event(), "x")
    assert "503" in str(info.value)


def test_mastodon_malformed_json():
    from freeze_bot.http import HttpResponse

    http = FakeHttp().queue(HttpResponse(200, b"not-json"))
    with pytest.raises(DeliveryError) as info:
        MastodonAdapter("https://m", "t", http=http).send(make_event(), "x")
    assert "invalid JSON" in str(info.value)


def test_mastodon_missing_status_id():
    http = FakeHttp().queue(json_response({"url": "https://m/@x/1"}))
    with pytest.raises(DeliveryError) as info:
        MastodonAdapter("https://m", "t", http=http).send(make_event(), "x")
    assert "missing status id" in str(info.value)


def test_mastodon_transport_failure():
    http = FakeHttp().queue(HttpTransportError("timeout"))
    with pytest.raises(DeliveryError):
        MastodonAdapter("https://m", "t", http=http).send(make_event(), "x")


def test_mastodon_invalid_visibility_rejected():
    with pytest.raises(ValueError):
        MastodonAdapter("https://m", "t", visibility="secret")


class FakeNostrTransport:
    def __init__(self, fail_relays=()):
        self.fail_relays = set(fail_relays)
        self.calls = []

    def publish(self, relay, event, timeout):
        self.calls.append((relay, event, timeout))
        if relay in self.fail_relays:
            raise DeliveryError("relay down")


def test_nostr_event_shape_and_signature():
    transport = FakeNostrTransport()
    adapter = NostrAdapter(
        "01".zfill(64),
        ["wss://relay.one", "wss://relay.two"],
        transport=transport,
        clock=lambda: 1_700_000_000,
    )
    adapter.send(make_event(), "hello nostr")
    assert len(transport.calls) == 2
    event = transport.calls[0][1]
    assert event["kind"] == 1
    assert event["created_at"] == 1_700_000_000
    assert event["content"] == "hello nostr"
    serialized = json.dumps(
        [0, event["pubkey"], event["created_at"], 1, [], event["content"]],
        separators=(",", ":"),
    ).encode()
    assert event["id"] == hashlib.sha256(serialized).hexdigest()
    assert schnorr_verify(
        bytes.fromhex(event["sig"]),
        bytes.fromhex(event["id"]),
        bytes.fromhex(event["pubkey"]),
    )


def test_nostr_succeeds_when_one_relay_works():
    transport = FakeNostrTransport(fail_relays={"wss://relay.one"})
    adapter = NostrAdapter(
        "01".zfill(64),
        ["wss://relay.one", "wss://relay.two"],
        transport=transport,
    )
    adapter.send(make_event(), "x")
    assert len(transport.calls) == 2


def test_nostr_fails_when_all_relays_fail():
    transport = FakeNostrTransport(fail_relays={"wss://relay.one", "wss://relay.two"})
    adapter = NostrAdapter(
        "01".zfill(64),
        ["wss://relay.one", "wss://relay.two"],
        transport=transport,
    )
    with pytest.raises(DeliveryError) as info:
        adapter.send(make_event(), "x")
    assert "all relays" in str(info.value)


def test_nostr_rejects_bad_relay_url():
    with pytest.raises(ValueError):
        NostrAdapter("01".zfill(64), ["https://not-a-relay"])


def test_console_adapter_writes(capsys):
    ConsoleAdapter().send(make_event(), "hello")
    output = capsys.readouterr().out
    assert "hello" in output
    assert "evt-1" in output
    assert "ethereum" in output


def test_adapter_factory_builds_all_optional_channels():
    import io

    from freeze_bot.adapters.base import build_adapters
    from freeze_bot.config import (
        AdapterConfig,
        MastodonConfig,
        MatrixConfig,
        NostrConfig,
        TelegramConfig,
        TwitterConfig,
        WebhookConfig,
    )

    class Transport:
        def publish(self, relay, event, timeout):
            return None

    config = AdapterConfig(
        console=True,
        webhook=WebhookConfig(url="https://hook.test", secret="s"),
        telegram=TelegramConfig(token="t", chat_id="c"),
        matrix=MatrixConfig(homeserver="https://m", access_token="a", room_id="!r:s"),
        nostr=NostrConfig(private_key="01".zfill(64), relays=("wss://r",)),
        mastodon=MastodonConfig(
            instance_url="https://mastodon.test", access_token="mastodon-token"
        ),
        twitter=TwitterConfig(
            api_key="k", api_secret="s", access_token="a", access_token_secret="as"
        ),
    )
    adapters = build_adapters(
        config, http=FakeHttp(), nostr_transport=Transport()
    )
    assert set(adapters) == {
        "console",
        "webhook",
        "telegram",
        "matrix",
        "nostr",
        "mastodon",
        "twitter",
    }
    stream = io.StringIO()
    from freeze_bot.adapters.console import ConsoleAdapter

    ConsoleAdapter(stream=stream).send(make_event(), "line")
    assert "line" in stream.getvalue()
