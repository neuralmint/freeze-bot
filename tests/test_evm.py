from __future__ import annotations

import pytest

from freeze_bot.chains.evm import (
    ADDED_BLACKLIST,
    BLACKLISTED,
    DESTROYED_BLACK_FUNDS,
    UNBLACKLISTED,
    USDC_ETHEREUM,
    USDT_ETHEREUM,
    EvmPoller,
    decode_log,
    event_topic,
)
from freeze_bot.config import EvmConfig
from freeze_bot.errors import ChainError
from freeze_bot.jsonrpc import JsonRpcError
from freeze_bot.utils import word_to_address

from .helpers import FakeRpc

TX = "0x" + "11" * 32
HOLDER = "0x" + "ab" * 20
HOLDER_WORD = "0" * 24 + HOLDER[2:]
OTHER_WORD = "0" * 24 + "cd" * 20


def usdt_log(**overrides):
    log = {
        "address": USDT_ETHEREUM.address.lower(),
        "topics": [ADDED_BLACKLIST],
        "data": "0x" + HOLDER_WORD,
        "blockNumber": "0x64",
        "logIndex": "0x2",
        "transactionHash": TX,
        "transactionIndex": "0x1",
        "blockHash": "0xblock",
    }
    log.update(overrides)
    return log


def test_topic_constants_are_recomputed_from_signatures():
    assert ADDED_BLACKLIST == event_topic("AddedBlackList(address)")
    assert DESTROYED_BLACK_FUNDS == event_topic("DestroyedBlackFunds(address,uint256)")
    assert BLACKLISTED == event_topic("Blacklisted(address)")
    assert UNBLACKLISTED == event_topic("UnBlacklisted(address)")
    assert ADDED_BLACKLIST.startswith("0x42e16015")


def test_verified_contract_registry():
    assert USDT_ETHEREUM.address == "0xdAC17F958D2ee523a2206206994597C13D831ec7"
    assert USDT_ETHEREUM.symbol == "USDT"
    assert USDT_ETHEREUM.decimals == 6
    assert USDC_ETHEREUM.address == "0xA0b86991c6218b36c1d19D4a2e9Eb0cE3606eB48"
    assert USDC_ETHEREUM.symbol == "USDC"
    assert USDC_ETHEREUM.decimals == 6


def test_decode_usdt_non_indexed_blacklist():
    event = decode_log(usdt_log(), USDT_ETHEREUM, 1)
    assert event is not None
    assert event.address == HOLDER
    assert event.kind == "blacklist"
    assert event.amount_raw is None
    assert event.event_id == f"evm:1:{TX}:2"
    assert event.block_number == 100
    assert event.extra["event"] == "AddedBlackList"


def test_decode_usdc_indexed_blacklist():
    log = {
        "address": USDC_ETHEREUM.address.lower(),
        "topics": [BLACKLISTED, "0x" + HOLDER_WORD],
        "data": "0x",
        "blockNumber": "0x10",
        "logIndex": "0x0",
        "transactionHash": TX,
    }
    event = decode_log(log, USDC_ETHEREUM, 1)
    assert event is not None
    assert event.address == HOLDER
    assert event.symbol == "USDC"
    assert event.contract == USDC_ETHEREUM.address


def test_decode_destroyed_black_funds_reads_amount():
    amount = 7_654_321_000
    log = usdt_log(
        topics=[DESTROYED_BLACK_FUNDS],
        data="0x" + HOLDER_WORD + f"{amount:064x}",
    )
    event = decode_log(log, USDT_ETHEREUM, 1)
    assert event is not None
    assert event.kind == "destroy"
    assert event.amount_raw == amount
    assert event.extra["event"] == "DestroyedBlackFunds"


def test_decode_ignores_unblacklist_and_unknown_topics():
    assert decode_log(usdt_log(topics=[UNBLACKLISTED], data="0x"), USDT_ETHEREUM, 1) is None
    assert decode_log(usdt_log(topics=["0x" + "99" * 32]), USDT_ETHEREUM, 1) is None
    assert decode_log(usdt_log(topics=[]), USDT_ETHEREUM, 1) is None


def test_decode_ignores_removed_reorged_log():
    assert decode_log(usdt_log(removed=True), USDT_ETHEREUM, 1) is None


def test_decode_ignores_missing_address():
    assert decode_log(usdt_log(data="0x"), USDT_ETHEREUM, 1) is None


def test_word_to_address_handles_topics_and_words():
    assert word_to_address("0x" + HOLDER_WORD) == HOLDER
    assert word_to_address(HOLDER_WORD) == HOLDER
    assert word_to_address("0x12") == ""


def make_poller(store, handler, **config_overrides):
    cfg = EvmConfig(
        confirmations=config_overrides.pop("confirmations", 12),
        block_range=config_overrides.pop("block_range", 2_000),
        initial_lookback_blocks=config_overrides.pop("initial_lookback_blocks", 50),
        max_chunks_per_poll=config_overrides.pop("max_chunks_per_poll", 10),
        start_block=config_overrides.pop("start_block", None),
        chain_id=1,
    )
    rpc = FakeRpc(handler)
    poller = EvmPoller(
        config=cfg,
        rpc=rpc,
        store=store,
        adapters=("console",),
        tokens=config_overrides.pop("tokens", (USDT_ETHEREUM,)),
    )
    return poller, rpc


def base_handler(logs):
    calls = {"get_logs": 0}

    def handler(method, params):
        if method == "eth_blockNumber":
            return hex(1000)
        if method == "eth_getLogs":
            calls["get_logs"] += 1
            return logs
        if method == "eth_call":
            return hex(2_500_000)
        if method == "eth_getBlockByNumber":
            return {"timestamp": hex(1_700_000_000)}
        raise AssertionError(method)

    return handler, calls


def test_evm_poll_end_to_end(store):
    handler, calls = base_handler([usdt_log()])
    poller, rpc = make_poller(store, handler)
    result = poller.poll(now=1_700_000_100)

    assert result[0].events_found == 1
    assert store.get_cursor(poller.source_for(USDT_ETHEREUM)) == "988"
    event = store.get_event(f"evm:1:{TX}:2")
    assert event is not None
    assert event.amount_raw == 2_500_000
    assert event.occurred_at == "2023-11-14T22:13:20Z"
    assert event.extra["amount_source"] == "balanceOf_at_block"
    assert len(store.pending_due(now=1_700_000_100)) == 1
    get_logs_params = [p for m, p in rpc.calls if m == "eth_getLogs"][0][0]
    assert int(get_logs_params["fromBlock"], 16) == 938
    assert int(get_logs_params["toBlock"], 16) == 988
    assert get_logs_params["topics"] == [[ADDED_BLACKLIST, DESTROYED_BLACK_FUNDS]]


def test_evm_empty_logs_still_advance_cursor(store):
    handler, _ = base_handler([])
    poller, _ = make_poller(store, handler)
    poller.poll(now=1_700_000_100)
    assert store.get_cursor(poller.source_for(USDT_ETHEREUM)) == "988"
    assert store.event_count() == 0


def test_evm_destroy_uses_event_amount_without_balance_call(store):
    log = usdt_log(
        topics=[DESTROYED_BLACK_FUNDS],
        data="0x" + HOLDER_WORD + f"{42_000_000:064x}",
    )
    handler, _ = base_handler([log])
    poller, rpc = make_poller(store, handler)
    poller.poll(now=1_700_000_100)
    assert not [m for m, _ in rpc.calls if m == "eth_call"]
    event = store.get_event(f"evm:1:{TX}:2")
    assert event.amount_raw == 42_000_000


def test_evm_balance_of_encoding(store):
    seen = {}

    def handler(method, params):
        if method == "eth_call":
            seen["params"] = params
            return hex(7)
        raise AssertionError(method)

    poller, _ = make_poller(store, handler)
    assert poller.balance_of(USDT_ETHEREUM.address, HOLDER, 123) == 7
    call = seen["params"][0]
    assert call["data"] == "0x70a08231" + "0" * 24 + HOLDER[2:]
    assert seen["params"][1] == hex(123)


def test_evm_balance_of_empty_result_is_zero(store):
    poller, _ = make_poller(store, lambda m, p: "0x")
    assert poller.balance_of(USDT_ETHEREUM.address, HOLDER, 1) == 0


def test_evm_balance_of_invalid_result_raises(store):
    poller, _ = make_poller(store, lambda m, p: "nonsense")
    with pytest.raises(ChainError):
        poller.balance_of(USDT_ETHEREUM.address, HOLDER, 1)


def test_evm_halves_block_range_on_provider_limit(store):
    state = {"calls": 0, "ranges": []}

    def handler(method, params):
        if method == "eth_blockNumber":
            return hex(1000)
        if method == "eth_getLogs":
            state["calls"] += 1
            query = params[0]
            state["ranges"].append(
                int(query["toBlock"], 16) - int(query["fromBlock"], 16) + 1
            )
            if state["calls"] == 1:
                raise JsonRpcError("eth_getLogs", -32005, "block range too large")
            return []
        raise AssertionError(method)

    poller, _ = make_poller(store, handler, block_range=100)
    poller.poll(now=1)
    assert state["ranges"][0] == 51
    assert state["ranges"][1] == 50
    assert store.get_cursor(poller.source_for(USDT_ETHEREUM)) == "988"


def test_evm_persistent_getlogs_error_does_not_advance_cursor(store):
    def handler(method, params):
        if method == "eth_blockNumber":
            return hex(1000)
        if method == "eth_getLogs":
            raise JsonRpcError("eth_getLogs", -32005, "too large")
        raise AssertionError(method)

    poller, _ = make_poller(
        store, handler, block_range=1, start_block=988
    )
    with pytest.raises(ChainError):
        poller.poll(now=1)
    assert store.get_cursor(poller.source_for(USDT_ETHEREUM)) is None
    assert store.health()["sources"][0]["last_error"]


def test_evm_token_failure_is_isolated(store):
    def handler(method, params):
        if method == "eth_blockNumber":
            return hex(1000)
        if method == "eth_getLogs":
            query = params[0]
            if query["address"].lower() == USDC_ETHEREUM.address.lower():
                raise RuntimeError("usdc provider down")
            return [usdt_log()]
        if method == "eth_call":
            return hex(1_000_000)
        if method == "eth_getBlockByNumber":
            return {"timestamp": hex(1_700_000_000)}
        raise AssertionError(method)

    poller, _ = make_poller(
        store, handler, tokens=(USDT_ETHEREUM, USDC_ETHEREUM)
    )
    with pytest.raises(ChainError):
        poller.poll(now=1)
    assert store.event_count() == 1
    statuses = {row["source"]: row for row in store.health()["sources"]}
    assert statuses[poller.source_for(USDT_ETHEREUM)]["last_error"] is None
    assert statuses[poller.source_for(USDC_ETHEREUM)]["last_error"]


def test_evm_confirmations_zero(store):
    seen = {}

    def handler(method, params):
        if method == "eth_blockNumber":
            return hex(1000)
        if method == "eth_getLogs":
            seen["to"] = int(params[0]["toBlock"], 16)
            return []
        raise AssertionError(method)

    poller, _ = make_poller(
        store, handler, confirmations=0, initial_lookback_blocks=0
    )
    poller.poll(now=1)
    assert seen["to"] == 1000


def test_evm_no_work_when_start_block_is_beyond_safe_head(store):
    def handler(method, params):
        if method == "eth_blockNumber":
            return hex(1000)
        raise AssertionError(method)

    poller, _ = make_poller(store, handler, start_block=2000)
    result = poller.poll(now=1)
    assert result[0].events_found == 0
    assert store.get_cursor(poller.source_for(USDT_ETHEREUM)) is None


def test_evm_rescan_dedupes_event(store):
    handler, _ = base_handler([usdt_log()])
    poller, _ = make_poller(store, handler)
    poller.poll(now=1_700_000_100)
    source = poller.source_for(USDT_ETHEREUM)
    store.set_cursor(source, "900")
    poller.poll(now=1_700_000_100)
    assert store.event_count() == 1
    assert len(store.pending_due(now=1_700_000_100)) == 1


def test_evm_timestamp_failure_does_not_drop_event(store):
    def handler(method, params):
        if method == "eth_blockNumber":
            return hex(1000)
        if method == "eth_getLogs":
            return [usdt_log()]
        if method == "eth_call":
            return hex(1)
        if method == "eth_getBlockByNumber":
            raise RuntimeError("archive unavailable")
        raise AssertionError(method)

    poller, _ = make_poller(store, handler)
    poller.poll(now=1)
    event = store.get_event(f"evm:1:{TX}:2")
    assert event is not None
    assert event.occurred_at is None


def test_evm_block_range_chunks_respect_max_chunks(store):
    def handler(method, params):
        if method == "eth_blockNumber":
            return hex(1000)
        if method == "eth_getLogs":
            return []
        raise AssertionError(method)

    poller, _ = make_poller(
        store,
        handler,
        block_range=10,
        max_chunks_per_poll=2,
        initial_lookback_blocks=100,
    )
    result = poller.poll(now=1)
    assert result[0].has_more is True
    assert store.get_cursor(poller.source_for(USDT_ETHEREUM)) == "907"


def test_evm_bad_logs_result_type(store):
    def handler(method, params):
        if method == "eth_blockNumber":
            return hex(1000)
        if method == "eth_getLogs":
            return {"not": "a list"}
        raise AssertionError(method)

    poller, _ = make_poller(store, handler)
    with pytest.raises(ChainError):
        poller.poll(now=1)
