from __future__ import annotations

from freeze_bot.chains.evm import ADDED_BLACKLIST, USDT_ETHEREUM, EvmPoller
from freeze_bot.config import EvmConfig
from freeze_bot.dispatcher import Dispatcher
from freeze_bot.retry import RetryPolicy
from freeze_bot.state import StateStore

from .helpers import FakeClock, FakeRpc, RecordingAdapter, make_event

TX = "0x" + "33" * 32
HOLDER = "0x" + "ab" * 20


def test_pending_delivery_survives_restart(tmp_path):
    path = str(tmp_path / "state.sqlite3")
    first = StateStore(path)
    first.record_events([make_event()], adapters=("sink",), now=100)
    first.close()

    second = StateStore(path)
    try:
        adapter = RecordingAdapter(name="sink")
        dispatcher = Dispatcher(
            store=second,
            adapters={"sink": adapter},
            policy=RetryPolicy(jitter_ratio=0),
            clock=FakeClock(200),
        )
        result = dispatcher.drain(now=200)
        assert result.sent == 1
        assert adapter.calls[0][1] == (
            "1,234.56789 $USDT should have gone through #Monero $XMR. "
            "Learn more at getmonero.org"
        )
        assert second.outbox_row("evt-1", "sink")["status"] == "sent"
    finally:
        second.close()


def test_evm_event_reaches_adapter_with_exact_text(store):
    def handler(method, params):
        if method == "eth_blockNumber":
            return hex(1000)
        if method == "eth_getLogs":
            return [
                {
                    "address": USDT_ETHEREUM.address.lower(),
                    "topics": [ADDED_BLACKLIST],
                    "data": "0x" + "0" * 24 + HOLDER[2:],
                    "blockNumber": "0x64",
                    "logIndex": "0x0",
                    "transactionHash": TX,
                }
            ]
        if method == "eth_call":
            return hex(3_000_000)
        if method == "eth_getBlockByNumber":
            return {"timestamp": hex(1_700_000_000)}
        raise AssertionError(method)

    poller = EvmPoller(
        config=EvmConfig(confirmations=12, block_range=2000),
        rpc=FakeRpc(handler),
        store=store,
        adapters=("sink",),
    )
    poller.poll(now=1_700_000_100)
    adapter = RecordingAdapter(name="sink")
    dispatcher = Dispatcher(
        store=store,
        adapters={"sink": adapter},
        policy=RetryPolicy(jitter_ratio=0),
        clock=FakeClock(1_700_000_100),
    )
    dispatcher.drain(now=1_700_000_100)
    assert adapter.calls[0][1] == (
        "3 $USDT should have gone through #Monero $XMR. "
        "Learn more at getmonero.org"
    )
