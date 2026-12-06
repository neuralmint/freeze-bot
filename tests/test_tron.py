from __future__ import annotations

import pytest

from freeze_bot.chains.tron import (
    TRON_USDT,
    TRON_USDT_EVENTS,
    TronClient,
    TronPoller,
    decode_tron_event,
)
from freeze_bot.config import TronConfig
from freeze_bot.errors import ChainError

from .helpers import FakeHttp, json_response

TX = "a" * 64
HEX_USER = "418ec921d4a124acc03102bedb70f1609d911eb7"
B58_USER = "TFwqyT5UxxPZqUCSrRCwJa2XrEziPGjbRN"


def event_item(**overrides):
    item = {
        "block_number": 88_629_543,
        "block_timestamp": 1_796_563_134_000,
        "transaction_id": TX,
        "event_index": 1,
        "event_name": "AddedBlackList",
        "result": {"0": "0x" + HEX_USER, "_user": "0x" + HEX_USER},
    }
    item.update(overrides)
    return item


def test_tron_base58_conversion():
    from freeze_bot.utils import tron_address_to_base58

    assert tron_address_to_base58(HEX_USER) == B58_USER
    assert tron_address_to_base58("0x" + HEX_USER) == B58_USER
    assert tron_address_to_base58(B58_USER) == B58_USER


def test_decode_tron_blacklist():
    spec = TRON_USDT_EVENTS[0]
    event = decode_tron_event(event_item(), spec)
    assert event is not None
    assert event.chain == "tron"
    assert event.address == B58_USER
    assert event.symbol == "USDT"
    assert event.decimals == 6
    assert event.amount_raw is None
    assert event.event_id == (
        f"tron:{TRON_USDT.lower()}:{TX}:1:AddedBlackList:{B58_USER.lower()}"
    )
    assert event.occurred_at == "2026-12-06T13:18:54Z"


def test_decode_tron_base58_passthrough():
    spec = TRON_USDT_EVENTS[0]
    event = decode_tron_event(event_item(result={"_user": B58_USER}), spec)
    assert event is not None
    assert event.address == B58_USER


def test_decode_tron_destroyed_reads_balance():
    spec = TRON_USDT_EVENTS[1]
    event = decode_tron_event(
        event_item(
            event_name="DestroyedBlackFunds",
            result={"_blackListedUser": HEX_USER, "_balance": "123456789"},
        ),
        spec,
    )
    assert event is not None
    assert event.kind == "destroy"
    assert event.amount_raw == 123456789
    assert event.extra["event"] == "DestroyedBlackFunds"


def test_decode_tron_hex_balance():
    spec = TRON_USDT_EVENTS[1]
    event = decode_tron_event(
        event_item(
            event_name="DestroyedBlackFunds",
            result={"_blackListedUser": HEX_USER, "_balance": "0x10"},
        ),
        spec,
    )
    assert event is not None
    assert event.amount_raw == 16


def test_decode_tron_rejects_wrong_event_name():
    assert decode_tron_event(event_item(), TRON_USDT_EVENTS[1]) is None


def test_decode_tron_rejects_missing_address():
    assert decode_tron_event(event_item(result={"_user": ""}), TRON_USDT_EVENTS[0]) is None


def test_decode_tron_event_index_changes_id():
    spec = TRON_USDT_EVENTS[0]
    a = decode_tron_event(event_item(event_index=1), spec)
    b = decode_tron_event(event_item(event_index=2), spec)
    assert a is not None and b is not None
    assert a.event_id != b.event_id


def test_tron_client_get_events_query_and_headers():
    http = FakeHttp()
    http.queue(
        json_response(
            {
                "success": True,
                "meta": {"fingerprint": "next-token"},
                "data": [event_item()],
            }
        )
    )
    client = TronClient("https://api.trongrid.io", api_key="key123", http=http)
    data, fingerprint = client.get_events(
        TRON_USDT, "AddedBlackList", since_ms=1234, limit=200
    )
    assert data and fingerprint == "next-token"
    request = http.requests[0]
    assert request["method"] == "GET"
    assert "event_name=AddedBlackList" in request["url"]
    assert "min_block_timestamp=1234" in request["url"]
    assert "only_confirmed=true" in request["url"]
    assert request["headers"]["TRON-PRO-API-KEY"] == "key123"


def test_tron_client_success_false_raises():
    http = FakeHttp()
    http.queue(json_response({"success": False, "Error": "bad request"}))
    client = TronClient("https://api.trongrid.io", http=http)
    with pytest.raises(ChainError):
        client.get_events(TRON_USDT, "AddedBlackList", since_ms=1, limit=1)


def test_tron_client_http_error_raises():
    http = FakeHttp()
    http.queue(json_response({"error": "down"}, status=503))
    client = TronClient("https://api.trongrid.io", http=http)
    with pytest.raises(ChainError):
        client.get_events(TRON_USDT, "AddedBlackList", since_ms=1, limit=1)


def test_tron_client_balance_of_shape():
    http = FakeHttp()
    http.queue(json_response({"result": {"result": True}, "constant_result": ["0x10"]}))
    client = TronClient("https://api.trongrid.io", http=http)
    assert client.balance_of(TRON_USDT, B58_USER) == 16
    request = http.requests[0]
    assert request["url"].endswith("/wallet/triggerconstantcontract")
    body = request["body"]
    assert body["function_selector"] == "balanceOf(address)"
    assert body["parameter"] == "0" * 24 + HEX_USER
    assert body["visible"] is True


def test_tron_client_balance_empty_is_zero():
    http = FakeHttp()
    http.queue(json_response({"result": {"result": True}, "constant_result": []}))
    client = TronClient("https://api.trongrid.io", http=http)
    assert client.balance_of(TRON_USDT, B58_USER) == 0


def test_tron_client_balance_rejected_raises():
    http = FakeHttp()
    http.queue(json_response({"result": {"result": False}}))
    client = TronClient("https://api.trongrid.io", http=http)
    with pytest.raises(ChainError):
        client.balance_of(TRON_USDT, B58_USER)


class FakeTronClient:
    def __init__(self, pages=None, balance=0, balance_error=None, fail_names=()):
        self.pages = {key: [list(value) for value in groups] for key, groups in (pages or {}).items()}
        self.balance = balance
        self.balance_error = balance_error
        self.fail_names = set(fail_names)
        self.calls = []
        self.balance_calls = []

    def get_events(self, contract, event_name, *, since_ms, limit, fingerprint=None):
        self.calls.append((contract, event_name, since_ms, limit, fingerprint))
        if event_name in self.fail_names:
            raise RuntimeError("tron event endpoint down")
        groups = self.pages.get(event_name, [])
        if groups:
            return groups.pop(0), "fingerprint" if groups else None
        return [], None

    def balance_of(self, contract, holder):
        self.balance_calls.append((contract, holder))
        if self.balance_error:
            raise self.balance_error
        return self.balance


def make_config(**overrides):
    values = dict(
        lookback_seconds=60,
        page_limit=2,
        max_pages_per_poll=5,
        usdt_contract=TRON_USDT,
    )
    values.update(overrides)
    return TronConfig(**values)


def make_poller(store, client, spec=TRON_USDT_EVENTS[0], **overrides):
    return TronPoller(
        config=make_config(**overrides),
        client=client,
        store=store,
        adapters=("console",),
        events=(spec,),
        clock=lambda: 1_700_000_000,
    )


def test_tron_poll_adds_balance_and_cursor(store):
    client = FakeTronClient(
        pages={"AddedBlackList": [[event_item()]]}, balance=2_000_000
    )
    poller = make_poller(store, client)
    result = poller.poll(now=1_700_000_000)
    assert result[0].events_found == 1
    assert store.get_cursor(poller.source_for(TRON_USDT_EVENTS[0])) == "1796563134000"
    event = store.get_event(
        f"tron:{TRON_USDT.lower()}:{TX}:1:AddedBlackList:{B58_USER.lower()}"
    )
    assert event is not None
    assert event.amount_raw == 2_000_000
    assert event.extra["amount_source"] == "balanceOf"
    assert client.calls[0][2] == (1_700_000_000 - 60) * 1000


def test_tron_poll_balance_failure_still_notifies(store):
    client = FakeTronClient(
        pages={"AddedBlackList": [[event_item()]]},
        balance_error=RuntimeError("tron balance down"),
    )
    poller = make_poller(store, client)
    poller.poll(now=1_700_000_000)
    event = store.get_event(
        f"tron:{TRON_USDT.lower()}:{TX}:1:AddedBlackList:{B58_USER.lower()}"
    )
    assert event is not None
    assert event.amount_raw is None
    assert "amount_error" in event.extra


def test_tron_poll_destroyed_does_not_call_balance(store):
    client = FakeTronClient(
        pages={"DestroyedBlackFunds": [[event_item(
            event_name="DestroyedBlackFunds",
            result={"_blackListedUser": HEX_USER, "_balance": "5000000"},
        )]]}
    )
    poller = make_poller(store, client, spec=TRON_USDT_EVENTS[1])
    poller.poll(now=1_700_000_000)
    assert client.balance_calls == []
    event = store.get_event(
        f"tron:{TRON_USDT.lower()}:{TX}:1:DestroyedBlackFunds:{B58_USER.lower()}"
    )
    assert event.amount_raw == 5_000_000


def test_tron_poll_dedupes_on_rescan(store):
    client = FakeTronClient(
        pages={"AddedBlackList": [[event_item()], [event_item()]]}, balance=1
    )
    poller = make_poller(store, client)
    poller.poll(now=1_700_000_000)
    poller.poll(now=1_700_000_100)
    assert store.event_count() == 1
    assert len(store.pending_due(now=9_999_999_999)) == 1


def test_tron_poll_paginates_with_fingerprint(store):
    client = FakeTronClient(
        pages={
            "AddedBlackList": [
                [event_item(event_index=1), event_item(event_index=2)],
                [event_item(event_index=3, block_timestamp=1_796_563_999_000)],
            ]
        },
        balance=1,
    )
    poller = make_poller(store, client)
    result = poller.poll(now=1_700_000_000)
    assert result[0].events_found == 3
    assert len(client.calls) == 2
    assert client.calls[1][4] == "fingerprint"
    assert store.get_cursor(poller.source_for(TRON_USDT_EVENTS[0])) == "1796563999000"


def test_tron_poll_isolates_event_failures(store):
    client = FakeTronClient(
        pages={
            "AddedBlackList": [[event_item()]],
            "DestroyedBlackFunds": [[event_item(event_name="DestroyedBlackFunds")]],
        },
        balance=1,
        fail_names={"DestroyedBlackFunds"},
    )
    poller = TronPoller(
        config=make_config(),
        client=client,
        store=store,
        adapters=("console",),
        events=TRON_USDT_EVENTS,
        clock=lambda: 1_700_000_000,
    )
    with pytest.raises(ChainError):
        poller.poll(now=1_700_000_000)
    assert store.event_count() == 1
    statuses = {row["source"]: row for row in store.health()["sources"]}
    assert statuses[poller.source_for(TRON_USDT_EVENTS[0])]["last_error"] is None
    assert statuses[poller.source_for(TRON_USDT_EVENTS[1])]["last_error"]


def test_tron_poll_no_data_leaves_cursor(store):
    client = FakeTronClient()
    poller = make_poller(store, client)
    result = poller.poll(now=1_700_000_000)
    assert result[0].events_found == 0
    assert store.get_cursor(poller.source_for(TRON_USDT_EVENTS[0])) is None
    assert store.health()["sources"][0]["last_success_at"] is not None


def test_tron_poll_skips_malformed_events(store):
    client = FakeTronClient(
        pages={"AddedBlackList": [[event_item(result={})]]}, balance=1
    )
    poller = make_poller(store, client)
    poller.poll(now=1_700_000_000)
    assert store.event_count() == 0
