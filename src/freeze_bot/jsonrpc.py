"""JSON-RPC client with rate limiting and provider error surfacing."""

from __future__ import annotations

import json
from typing import Any, Protocol

from .errors import ChainError
from .http import HttpClient
from .ratelimit import NoopLimiter


class Limiter(Protocol):
    def acquire(self, tokens: float = 1.0) -> float: ...


class JsonRpcError(ChainError):
    def __init__(self, method: str, code: Any, message: str, data: Any = None) -> None:
        super().__init__(f"RPC {method} failed ({code}): {message}")
        self.method = method
        self.code = code
        self.message = message
        self.data = data


class JsonRpcClient:
    def __init__(
        self,
        url: str,
        http: HttpClient | None = None,
        limiter: Limiter | None = None,
        timeout: float = 30.0,
    ) -> None:
        self.url = url
        self.http = http or HttpClient(timeout=timeout)
        self.limiter = limiter or NoopLimiter()
        self._id = 0

    def call(self, method: str, params: list[Any] | None = None) -> Any:
        self.limiter.acquire()
        self._id += 1
        response = self.http.post_json(
            self.url,
            {"jsonrpc": "2.0", "id": self._id, "method": method, "params": params or []},
        )
        if response.status < 200 or response.status >= 300:
            raise JsonRpcError(method, "http", f"HTTP {response.status}")
        try:
            payload = json.loads(response.body.decode())
        except (ValueError, UnicodeDecodeError) as exc:
            raise JsonRpcError(method, "parse", f"invalid JSON: {exc}") from exc
        if not isinstance(payload, dict):
            raise JsonRpcError(method, "parse", "response is not a JSON object")
        if payload.get("error") is not None:
            error = payload["error"]
            if isinstance(error, dict):
                raise JsonRpcError(
                    method,
                    error.get("code"),
                    str(error.get("message", "unknown error")),
                    error.get("data"),
                )
            raise JsonRpcError(method, "unknown", str(error))
        if "result" not in payload:
            raise JsonRpcError(method, "missing-result", "response has no result")
        return payload["result"]
