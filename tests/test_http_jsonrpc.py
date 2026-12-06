from __future__ import annotations

import io
import json
import urllib.error
import urllib.request

import pytest

from freeze_bot.errors import HttpTransportError
from freeze_bot.http import HttpClient, HttpResponse, url_with_query
from freeze_bot.jsonrpc import JsonRpcClient, JsonRpcError

from .helpers import FakeHttp, json_response


class FakeUrlResponse:
    def __init__(self, status=200, body=b"{}", headers=None):
        self.status = status
        self._body = body
        self.headers = dict(headers or {})

    def read(self):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def test_http_request_success(monkeypatch):
    captured = {}

    def fake_urlopen(request, timeout):
        captured["request"] = request
        captured["timeout"] = timeout
        return FakeUrlResponse(body=b'{"ok":true}', headers={"X-Test": "1"})

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    response = HttpClient(timeout=7).request("GET", "https://example.test/x")
    assert response.status == 200
    assert response.json() == {"ok": True}
    assert response.headers["X-Test"] == "1"
    assert captured["timeout"] == 7
    assert captured["request"].get_method() == "GET"


def test_http_post_json_encoding(monkeypatch):
    captured = {}

    def fake_urlopen(request, timeout):
        captured["body"] = request.data
        captured["content_type"] = request.get_header("Content-type")
        captured["user_agent"] = request.get_header("User-agent")
        return FakeUrlResponse()

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    HttpClient().post_json("https://example.test", {"a": 1})
    assert json.loads(captured["body"]) == {"a": 1}
    assert captured["content_type"] == "application/json"
    assert captured["user_agent"].startswith("freeze-interactions-bot")


def test_http_put_json(monkeypatch):
    captured = {}
    monkeypatch.setattr(
        urllib.request,
        "urlopen",
        lambda request, timeout: (
            captured.update(method=request.get_method(), body=request.data)
            or FakeUrlResponse()
        ),
    )
    HttpClient().put_json("https://example.test", {"a": 2})
    assert captured["method"] == "PUT"
    assert json.loads(captured["body"]) == {"a": 2}


def test_http_error_response_is_returned(monkeypatch):
    def fake_urlopen(request, timeout):
        raise urllib.error.HTTPError(
            "https://example.test",
            503,
            "unavailable",
            {"X": "y"},
            io.BytesIO(b"down"),
        )

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    response = HttpClient().request("GET", "https://example.test")
    assert response.status == 503
    assert response.text() == "down"
    assert response.headers["X"] == "y"


def test_http_transport_error_hides_url(monkeypatch):
    def fake_urlopen(request, timeout):
        raise urllib.error.URLError("connection refused")

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    with pytest.raises(HttpTransportError) as info:
        HttpClient().request("GET", "https://example.test/secret-token")
    assert "secret-token" not in str(info.value)


def test_url_with_query():
    assert url_with_query("https://x", {"a": 1, "b": None}) == "https://x?a=1"
    assert url_with_query("https://x?z=0", {"a": "b c"}) == "https://x?z=0&a=b+c"
    assert url_with_query("https://x", {}) == "https://x"


def test_jsonrpc_success_increments_id():
    http = FakeHttp()
    http.queue(json_response({"jsonrpc": "2.0", "id": 1, "result": "ok"}))
    client = JsonRpcClient("https://rpc.test", http=http)
    assert client.call("eth_blockNumber") == "ok"
    assert http.requests[0]["body"]["method"] == "eth_blockNumber"
    assert http.requests[0]["body"]["id"] == 1


def test_jsonrpc_uses_limiter():
    class Limiter:
        calls = 0

        def acquire(self, tokens=1.0):
            self.calls += 1

    http = FakeHttp().queue(json_response({"result": 1}))
    limiter = Limiter()
    JsonRpcClient("https://rpc.test", http=http, limiter=limiter).call("x")
    assert limiter.calls == 1


def test_jsonrpc_http_error():
    http = FakeHttp().queue(HttpResponse(500, b"nope"))
    with pytest.raises(JsonRpcError) as info:
        JsonRpcClient("https://rpc.test", http=http).call("x")
    assert info.value.code == "http"


def test_jsonrpc_invalid_json():
    http = FakeHttp().queue(HttpResponse(200, b"not json"))
    with pytest.raises(JsonRpcError):
        JsonRpcClient("https://rpc.test", http=http).call("x")


def test_jsonrpc_non_object():
    http = FakeHttp().queue(HttpResponse(200, b"[]"))
    with pytest.raises(JsonRpcError):
        JsonRpcClient("https://rpc.test", http=http).call("x")


def test_jsonrpc_error_object():
    http = FakeHttp().queue(
        json_response({"error": {"code": -32005, "message": "range", "data": 1}})
    )
    with pytest.raises(JsonRpcError) as info:
        JsonRpcClient("https://rpc.test", http=http).call("eth_getLogs")
    assert info.value.code == -32005
    assert info.value.data == 1


def test_jsonrpc_error_string():
    http = FakeHttp().queue(json_response({"error": "bad"}))
    with pytest.raises(JsonRpcError) as info:
        JsonRpcClient("https://rpc.test", http=http).call("x")
    assert info.value.code == "unknown"


def test_jsonrpc_missing_result():
    http = FakeHttp().queue(json_response({"jsonrpc": "2.0"}))
    with pytest.raises(JsonRpcError):
        JsonRpcClient("https://rpc.test", http=http).call("x")
