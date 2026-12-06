"""X/Twitter API v2 adapter using OAuth 1.0a user context.

OAuth 1.0a is implemented directly to avoid a dependency on requests-oauthlib.
Posting requires a user-context access token; app-only bearer tokens cannot
create posts.  Credentials are optional, and the adapter is only built when all
four values are configured.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import time
import urllib.parse
from typing import Callable

from ..errors import DeliveryError, HttpTransportError
from ..http import HttpClient
from ..models import FreezeEvent

TWEET_URL = "https://api.twitter.com/2/tweets"
MAX_TWEET_LENGTH = 280


def _quote(value: str) -> str:
    return urllib.parse.quote(str(value), safe="-._~")


class TwitterAdapter:
    name = "twitter"

    def __init__(
        self,
        api_key: str,
        api_secret: str,
        access_token: str,
        access_token_secret: str,
        *,
        http: HttpClient | None = None,
        nonce_factory: Callable[[], str] = lambda: secrets.token_hex(16),
        timestamp_factory: Callable[[], int] = lambda: int(time.time()),
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.api_key = api_key
        self.api_secret = api_secret
        self.access_token = access_token
        self.access_token_secret = access_token_secret
        self.http = http or HttpClient()
        self.nonce_factory = nonce_factory
        self.timestamp_factory = timestamp_factory
        self.clock = clock

    def authorization_header(self) -> str:
        oauth = {
            "oauth_consumer_key": self.api_key,
            "oauth_nonce": self.nonce_factory(),
            "oauth_signature_method": "HMAC-SHA1",
            "oauth_timestamp": str(self.timestamp_factory()),
            "oauth_token": self.access_token,
            "oauth_version": "1.0",
        }
        parameter_string = "&".join(
            f"{_quote(key)}={_quote(oauth[key])}" for key in sorted(oauth)
        )
        base_string = "&".join(
            ["POST", _quote(TWEET_URL), _quote(parameter_string)]
        )
        key = f"{_quote(self.api_secret)}&{_quote(self.access_token_secret)}".encode()
        digest = hmac.new(key, base_string.encode(), hashlib.sha1).digest()
        oauth["oauth_signature"] = base64.b64encode(digest).decode()
        header = ", ".join(
            f'{_quote(key)}="{_quote(oauth[key])}"' for key in sorted(oauth)
        )
        return "OAuth " + header

    def send(self, event: FreezeEvent, text: str) -> None:
        if len(text) > MAX_TWEET_LENGTH:
            raise DeliveryError(
                f"tweet exceeds {MAX_TWEET_LENGTH} characters ({len(text)})"
            )
        try:
            response = self.http.post_json(
                TWEET_URL,
                {"text": text},
                headers={"Authorization": self.authorization_header()},
            )
        except HttpTransportError as exc:
            raise DeliveryError(f"twitter transport error: {exc}") from exc
        if response.status == 429:
            retry_after = None
            reset = response.headers.get("x-rate-limit-reset")
            if reset:
                try:
                    retry_after = max(0.0, float(reset) - self.clock())
                except (TypeError, ValueError):
                    retry_after = None
            raise DeliveryError("twitter rate limited (HTTP 429)", retry_after)
        if response.status < 200 or response.status >= 300:
            raise DeliveryError(
                f"twitter HTTP {response.status}: {response.text()[:300]}"
            )
