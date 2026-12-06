"""Minimal, injectable HTTP client.

Adapters and chain pollers depend on this small surface, which keeps tests
network-free without patching urllib globally.
"""

from __future__ import annotations

import json
import socket
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Mapping

from .errors import HttpTransportError

USER_AGENT = "freeze-interactions-bot/1.0 (+https://www.getmonero.org/)"


@dataclass(frozen=True)
class HttpResponse:
    status: int
    body: bytes
    headers: Mapping[str, str] = field(default_factory=dict)
    url: str = ""

    def text(self) -> str:
        return self.body.decode("utf-8", "replace")

    def json(self) -> Any:
        return json.loads(self.body.decode("utf-8"))


class HttpClient:
    def __init__(self, timeout: float = 20.0, user_agent: str = USER_AGENT) -> None:
        self.timeout = timeout
        self.user_agent = user_agent

    def request(
        self,
        method: str,
        url: str,
        *,
        body: bytes | None = None,
        headers: Mapping[str, str] | None = None,
    ) -> HttpResponse:
        request_headers = {"User-Agent": self.user_agent}
        if headers:
            request_headers.update(headers)
        request = urllib.request.Request(
            url, data=body, headers=request_headers, method=method.upper()
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                return HttpResponse(
                    status=int(response.status),
                    body=response.read(),
                    headers=dict(response.headers.items()),
                    url=url,
                )
        except urllib.error.HTTPError as exc:  # response with a non-2xx status
            try:
                body = exc.read()
                headers = dict(exc.headers.items()) if exc.headers else {}
                status = int(exc.code)
            finally:
                exc.close()
            return HttpResponse(status=status, body=body, headers=headers, url=url)
        except (urllib.error.URLError, socket.timeout, TimeoutError, OSError) as exc:
            # Deliberately does not include the URL: it may embed bot tokens.
            raise HttpTransportError(f"HTTP transport failure: {type(exc).__name__}") from exc

    def post_json(
        self,
        url: str,
        payload: Any,
        *,
        headers: Mapping[str, str] | None = None,
    ) -> HttpResponse:
        request_headers = {"Content-Type": "application/json"}
        if headers:
            request_headers.update(headers)
        body = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode()
        return self.request("POST", url, body=body, headers=request_headers)

    def get_json(
        self, url: str, *, headers: Mapping[str, str] | None = None
    ) -> HttpResponse:
        return self.request("GET", url, headers=headers)

    def put_json(
        self,
        url: str,
        payload: Any,
        *,
        headers: Mapping[str, str] | None = None,
    ) -> HttpResponse:
        request_headers = {"Content-Type": "application/json"}
        if headers:
            request_headers.update(headers)
        body = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode()
        return self.request("PUT", url, body=body, headers=request_headers)


def url_with_query(base: str, params: Mapping[str, Any]) -> str:
    encoded = urllib.parse.urlencode(
        {key: value for key, value in params.items() if value is not None}
    )
    if not encoded:
        return base
    separator = "&" if "?" in base else "?"
    return f"{base}{separator}{encoded}"
