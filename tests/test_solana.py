from __future__ import annotations

import base64
import struct

import pytest

from freeze_bot.chains.solana import (
    METAPLEX_PROGRAM,
    TOKEN_2022_PROGRAM,
    TOKEN_PROGRAM,
    SolanaClient,
    SolanaPoller,
    parse_metaplex_symbol,
)
from freeze_bot.config import SolanaConfig
from freeze_bot.errors import ChainError

from .helpers import FakeRpc

USDT_MINT = "Es9vMFrzaCERmJfrF4H2FYD4KCoNkY11McCe8BenwNYB"
USDC_MINT = "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v"
TOKEN_ACCOUNT = "TokenAcct111111111111111111111111111111111"
OWNER = "Owner111111111111111111111111111111111111111"
AUTHORITY = "Authority11111111111111111111111111111111111"


def freeze_ix(program=TOKEN_PROGRAM, account=TOKEN_ACCOUNT, mint=USDT_MINT):
    return {
        "programId": program,
        "parsed": {
            "type": "freezeAccount",
            "info": {"account": account, "mint": mint, "freezeAuthority": AUTHORITY},
        },
        "stackHeight": 2,
    }


def transaction(
    *,
    outer=None,
    inner=None,
    balances=None,
    err=None,
    keys=None,
    block_time=1_700_000_000,
    slot=123,
):
    account_keys = keys or [
        {"pubkey": "Payer111111111111111111111111111111111111111", "signer": True},
        {"pubkey": TOKEN_ACCOUNT, "writable": True},
        {"pubkey": USDT_MINT},
        {"pubkey": AUTHORITY},
    ]
    token_balance = {
        "accountIndex": 1,
        "mint": USDT_MINT,
        "owner": OWNER,
        "uiTokenAmount": {
            "amount": "1234567890",
            "decimals": 6,
            "uiAmount": 1234.56789,
            "uiAmountString": "1234.56789",
        },
    }
    if balances is None:
        balances = [token_balance]
    return {
        "slot": slot,
        "blockTime": block_time,
        "meta": {
            "err": err,
            "innerInstructions": [{"index": 0, "instructions": inner or []}],
            "preTokenBalances": balances,
            "postTokenBalances": balances,
        },
        "transaction": {
            "message": {
                "accountKeys": account_keys,
                "instructions": outer or [],
            }
        },
    }


def make_poller(store, client, **overrides):
    values = dict(
        programs=(TOKEN_PROGRAM,),
        signature_limit=10,
        max_pages_per_poll=5,
        initial_transactions=25,
    )
    values.update(overrides)
    return SolanaPoller(
        config=SolanaConfig(**values),
        client=client,
        store=store,
        adapters=("console",),
        clock=lambda: 1_700_000_000,
    )


class FakeSolanaClient:
    def __init__(
        self,
        *,
        signatures=None,
        transactions=None,
        token_balances=None,
        mint_info=None,
        metaplex=None,
        signatures_by_program=None,
    ):
        self.signatures = signatures or []
        self.signatures_by_program = signatures_by_program or {}
        self.transactions = transactions or {}
        self.token_balances = token_balances or {}
        self.mint_info = mint_info or {}
        self.metaplex = metaplex or {}
        self.signature_calls = []
        self.transaction_calls = []
        self.balance_calls = []
        self.mint_calls = []
        self.metaplex_calls = []

    def get_signatures(self, program, *, limit, before=None):
        self.signature_calls.append((program, limit, before))
        source = self.signatures_by_program.get(program, self.signatures)
        return list(source[:limit])

    def get_transaction(self, signature):
        self.transaction_calls.append(signature)
        return self.transactions.get(signature)

    def get_token_account_balance(self, account):
        self.balance_calls.append(account)
        return self.token_balances.get(account)

    def get_mint_info(self, mint):
        self.mint_calls.append(mint)
        return self.mint_info.get(mint)

    def get_metaplex_symbol(self, mint):
        self.metaplex_calls.append(mint)
        return self.metaplex.get(mint)


def test_parse_outer_freeze_with_balance(store):
    client = FakeSolanaClient()
    poller = make_poller(store, client)
    events = poller.parse_transaction("sig1", transaction(outer=[freeze_ix()]))
    assert len(events) == 1
    event = events[0]
    assert event.chain == "solana"
    assert event.event_id == "solana:sig1:outer:0"
    assert event.address == OWNER
    assert event.symbol == "USDT"
    assert event.decimals == 6
    assert event.amount_raw == 1_234_567_890
    assert event.extra["token_account"] == TOKEN_ACCOUNT
    assert event.extra["program"] == TOKEN_PROGRAM
    assert event.occurred_at == "2023-11-14T22:13:20Z"


def test_parse_inner_token2022_freeze(store):
    client = FakeSolanaClient()
    poller = make_poller(store, client)
    events = poller.parse_transaction(
        "sig2",
        transaction(inner=[freeze_ix(program=TOKEN_2022_PROGRAM)]),
    )
    assert len(events) == 1
    assert events[0].event_id == "solana:sig2:inner:0:0"
    assert events[0].extra["program"] == TOKEN_2022_PROGRAM


def test_parse_outer_and_inner_are_distinct(store):
    client = FakeSolanaClient()
    poller = make_poller(store, client)
    events = poller.parse_transaction(
        "sig3",
        transaction(
            outer=[freeze_ix()],
            inner=[freeze_ix(program=TOKEN_2022_PROGRAM)],
        ),
    )
    assert len(events) == 2
    assert {event.event_id for event in events} == {
        "solana:sig3:outer:0",
        "solana:sig3:inner:0:0",
    }


def test_failed_transaction_has_no_events(store):
    poller = make_poller(store, FakeSolanaClient())
    assert poller.parse_transaction(
        "sig", transaction(outer=[freeze_ix()], err={"InstructionError": [0, 1]})
    ) == []


def test_wrong_program_and_type_ignored(store):
    poller = make_poller(store, FakeSolanaClient())
    wrong_program = freeze_ix(program="SomeOtherProgram")
    wrong_type = freeze_ix()
    wrong_type["parsed"]["type"] = "thawAccount"
    assert poller.parse_transaction(
        "sig", transaction(outer=[wrong_program, wrong_type])
    ) == []


def test_missing_account_or_mint_ignored(store):
    poller = make_poller(store, FakeSolanaClient())
    incomplete = freeze_ix()
    del incomplete["parsed"]["info"]["account"]
    assert poller.parse_transaction("sig", transaction(outer=[incomplete])) == []


def test_unknown_mint_uses_metaplex_symbol_and_mint_decimals(store):
    mint = "CustomMint1111111111111111111111111111111111"
    client = FakeSolanaClient(
        metaplex={mint: "custom"},
        mint_info={mint: {"decimals": 9}},
        token_balances={"token-custom": {"uiTokenAmount": {"amount": "5", "decimals": 9}}},
    )
    poller = make_poller(store, client)
    ix = freeze_ix(account="token-custom", mint=mint)
    events = poller.parse_transaction(
        "sig", transaction(outer=[ix], balances=[])
    )
    assert len(events) == 1
    assert events[0].symbol == "CUSTOM"
    assert events[0].decimals == 9
    assert events[0].amount_raw == 5
    assert client.balance_calls == ["token-custom"]


def test_unknown_mint_without_decimals_reports_unknown_amount(store):
    mint = "CustomMint2222222222222222222222222222222222"
    client = FakeSolanaClient(
        token_balances={"token-x": {"uiTokenAmount": {"amount": "5"}}}
    )
    poller = make_poller(store, client)
    events = poller.parse_transaction(
        "sig",
        transaction(outer=[freeze_ix(account="token-x", mint=mint)], balances=[]),
    )
    assert len(events) == 1
    assert events[0].amount_raw is None
    assert events[0].decimals == 0


def test_fallback_token_account_balance_direct_shape(store):
    client = FakeSolanaClient(
        token_balances={
            "token-direct": {"amount": "42", "decimals": 6, "uiAmountString": "0.000042"}
        }
    )
    poller = make_poller(store, client)
    events = poller.parse_transaction(
        "sig",
        transaction(
            outer=[freeze_ix(account="token-direct")],
            balances=[],
        ),
    )
    assert events[0].amount_raw == 42
    assert events[0].decimals == 6


def test_balance_lookup_failure_is_unknown_not_zero(store):
    class BrokenClient(FakeSolanaClient):
        def get_token_account_balance(self, account):
            raise RuntimeError("rpc down")

    client = BrokenClient()
    poller = make_poller(store, client)
    events = poller.parse_transaction(
        "sig", transaction(outer=[freeze_ix()], balances=[])
    )
    assert events[0].amount_raw is None


def test_usdc_registry(store):
    poller = make_poller(store, FakeSolanaClient())
    events = poller.parse_transaction(
        "sig",
        transaction(
            outer=[freeze_ix(mint=USDC_MINT)],
            keys=[
                {"pubkey": "Payer111111111111111111111111111111111111111"},
                {"pubkey": TOKEN_ACCOUNT},
                {"pubkey": USDC_MINT},
            ],
            balances=[
                {
                    "accountIndex": 1,
                    "mint": USDC_MINT,
                    "owner": OWNER,
                    "uiTokenAmount": {"amount": "1234567890", "decimals": 6},
                }
            ],
        ),
    )
    assert events[0].symbol == "USDC"
    assert events[0].amount_raw == 1_234_567_890


def test_parse_metaplex_symbol_layout():
    mint_bytes = bytes(range(32))
    mint = _b58(mint_bytes)
    raw = (
        b"\x04"
        + b"\x11" * 32
        + mint_bytes
        + struct.pack("<I", 4)
        + b"Name"
        + struct.pack("<I", 6)
        + b"SYMBOL"
        + struct.pack("<I", 0)
    )
    assert parse_metaplex_symbol(raw, mint) == "SYMBOL"
    assert parse_metaplex_symbol(b"short", mint) is None
    assert parse_metaplex_symbol(raw, _b58(b"\x22" * 32)) is None


def _b58(raw: bytes) -> str:
    from freeze_bot.utils import base58_encode

    return base58_encode(raw)


def test_parse_metaplex_invalid_mint_returns_none():
    assert parse_metaplex_symbol(b"\x04" + b"\x00" * 70, "not-a-key") is None


def test_solana_client_rpc_parameters():
    rpc = FakeRpc(
        lambda method, params: {
            "getSignaturesForAddress": [{"signature": "s"}],
            "getTransaction": {"slot": 1},
            "getTokenAccountBalance": {"value": {"amount": "1", "decimals": 6}},
            "getAccountInfo": {"value": {"data": {"parsed": {"info": {"decimals": 6}}}}},
            "getProgramAccounts": [],
        }[method]
    )
    client = SolanaClient(rpc)
    assert client.get_signatures(TOKEN_PROGRAM, limit=5, before="old") == [
        {"signature": "s"}
    ]
    assert client.get_transaction("s") == {"slot": 1}
    assert client.get_token_account_balance("acct")["amount"] == "1"
    assert client.get_mint_info(USDT_MINT)["decimals"] == 6
    assert client.get_metaplex_symbol(USDT_MINT) is None
    methods = [method for method, _ in rpc.calls]
    assert methods == [
        "getSignaturesForAddress",
        "getTransaction",
        "getTokenAccountBalance",
        "getAccountInfo",
        "getProgramAccounts",
    ]
    assert rpc.calls[0][1][1]["before"] == "old"
    filters = rpc.calls[-1][1][1]["filters"]
    assert filters[0]["dataSize"] == 679
    assert filters[1]["memcmp"]["bytes"] == USDT_MINT


def test_poll_processes_initial_backfill_oldest_first(store):
    client = FakeSolanaClient(
        signatures=[{"signature": "s3"}, {"signature": "s2"}, {"signature": "s1"}],
        transactions={
            "s3": transaction(outer=[freeze_ix()]),
            "s2": transaction(),
            "s1": transaction(),
        },
    )
    poller = make_poller(store, client, initial_transactions=2)
    result = poller.poll(now=1_700_000_000)
    assert result[0].events_found == 1
    assert client.transaction_calls == ["s2", "s3"]
    assert store.get_cursor(poller.source_for(TOKEN_PROGRAM)) == "s3"
    assert store.event_count() == 1


def test_poll_initial_zero_baselines_without_notifications(store):
    client = FakeSolanaClient(signatures=[{"signature": "s3"}, {"signature": "s2"}])
    poller = make_poller(store, client, initial_transactions=0)
    result = poller.poll(now=1_700_000_000)
    assert result[0].events_found == 0
    assert client.transaction_calls == []
    assert store.get_cursor(poller.source_for(TOKEN_PROGRAM)) == "s3"


def test_poll_only_processes_newer_than_cursor(store):
    client = FakeSolanaClient(
        signatures=[
            {"signature": "s5"},
            {"signature": "s4"},
            {"signature": "s3"},
            {"signature": "s2"},
        ],
        transactions={
            "s5": transaction(outer=[freeze_ix()]),
            "s4": transaction(),
        },
    )
    poller = make_poller(store, client, initial_transactions=1)
    source = poller.source_for(TOKEN_PROGRAM)
    store.set_cursor(source, "s3")
    result = poller.poll(now=1_700_000_000)
    assert result[0].events_found == 1
    assert client.transaction_calls == ["s4", "s5"]
    assert store.get_cursor(source) == "s5"


def test_poll_paginates_until_cursor(store):
    client = FakeSolanaClient(
        signatures=[{"signature": "s5"}, {"signature": "s4"}],
        transactions={"s5": transaction(), "s4": transaction()},
    )
    poller = make_poller(store, client, signature_limit=2, initial_transactions=1)
    source = poller.source_for(TOKEN_PROGRAM)
    store.set_cursor(source, "s3")
    # First page has no cursor; second page would be retrieved by before=s4.
    call_state = {"n": 0}

    def paged(program, *, limit, before=None):
        call_state["n"] += 1
        if call_state["n"] == 1:
            return [{"signature": "s5"}, {"signature": "s4"}]
        return [{"signature": "s3"}, {"signature": "s2"}]

    client.get_signatures = paged
    result = poller.poll(now=1_700_000_000)
    assert result[0].events_found == 0
    assert client.transaction_calls == ["s4", "s5"]
    assert store.get_cursor(source) == "s5"


def test_poll_skips_failed_signature_without_fetch(store):
    client = FakeSolanaClient(
        signatures=[{"signature": "s1", "err": {"InstructionError": [0, 1]}}]
    )
    poller = make_poller(store, client, initial_transactions=1)
    result = poller.poll(now=1_700_000_000)
    assert result[0].events_found == 0
    assert client.transaction_calls == []
    assert store.get_cursor(poller.source_for(TOKEN_PROGRAM)) == "s1"


def test_missing_transaction_aborts_without_advancing_cursor(store):
    client = FakeSolanaClient(
        signatures=[{"signature": "s2"}, {"signature": "s1"}],
        transactions={"s1": transaction()},
    )
    poller = make_poller(store, client, initial_transactions=2)
    with pytest.raises(ChainError):
        poller.poll(now=1_700_000_000)
    # s1 processed, then s2 was unavailable; cursor points at s1.
    assert store.get_cursor(poller.source_for(TOKEN_PROGRAM)) == "s1"
    assert store.event_count() == 0


def test_poll_dedupes_across_restarts(tmp_path):
    from freeze_bot.state import StateStore

    path = str(tmp_path / "solana.sqlite3")
    first = StateStore(path)
    try:
        client = FakeSolanaClient(
            signatures=[{"signature": "s1"}],
            transactions={"s1": transaction(outer=[freeze_ix()])},
        )
        poller = make_poller(first, client, initial_transactions=1)
        poller.poll(now=1_700_000_000)
        assert first.event_count() == 1
    finally:
        first.close()

    second = StateStore(path)
    try:
        client = FakeSolanaClient(
            signatures=[{"signature": "s1"}, {"signature": "s0"}],
            transactions={"s1": transaction(outer=[freeze_ix()])},
        )
        poller = make_poller(second, client, initial_transactions=1)
        # Simulate a reorg/backfill cursor reset; s1 is re-read but deduped.
        second.set_cursor(poller.source_for(TOKEN_PROGRAM), "s0")
        result = poller.poll(now=1_700_000_100)
        assert result[0].events_found == 0
        assert second.event_count() == 1
        assert len(second.pending_due(now=9_999_999_999)) == 1
    finally:
        second.close()


def test_poll_no_signatures_marks_success(store):
    poller = make_poller(store, FakeSolanaClient())
    result = poller.poll(now=1_700_000_000)
    assert result[0].events_found == 0
    assert store.health()["sources"][0]["last_success_at"] is not None


def test_poll_program_failure_isolated(store):
    client = FakeSolanaClient(
        signatures_by_program={
            TOKEN_PROGRAM: [{"signature": "s1"}],
            TOKEN_2022_PROGRAM: [],
        },
        transactions={"s1": transaction(outer=[freeze_ix()])},
    )
    poller = make_poller(
        store, client, programs=(TOKEN_PROGRAM, TOKEN_2022_PROGRAM)
    )

    def fail(program, *, limit, before=None):
        if program == TOKEN_2022_PROGRAM:
            raise RuntimeError("token-2022 rpc down")
        return [{"signature": "s1"}]

    client.get_signatures = fail
    with pytest.raises(ChainError):
        poller.poll(now=1_700_000_000)
    assert store.event_count() == 1
    statuses = {row["source"]: row for row in store.health()["sources"]}
    assert statuses[poller.source_for(TOKEN_PROGRAM)]["last_error"] is None
    assert statuses[poller.source_for(TOKEN_2022_PROGRAM)]["last_error"]


def test_solana_client_parses_metaplex_account():
    from freeze_bot.utils import base58_decode

    raw = (
        b"\x04"
        + b"\x11" * 32
        + base58_decode(USDT_MINT)
        + struct.pack("<I", 1)
        + b"N"
        + struct.pack("<I", 4)
        + b"USDT"
        + struct.pack("<I", 0)
    )
    account_data = [base64.b64encode(raw).decode(), "base64"]
    rpc = FakeRpc(
        lambda method, params: [
            {"pubkey": "meta", "account": {"data": account_data, "owner": METAPLEX_PROGRAM}}
        ]
    )
    client = SolanaClient(rpc)
    assert client.get_metaplex_symbol(USDT_MINT) == "USDT"


def test_solana_client_ignores_bad_metaplex_data():
    bad = ["not-base64!!", "base64"]
    rpc = FakeRpc(
        lambda method, params: [{"pubkey": "meta", "account": {"data": bad}}]
    )
    assert SolanaClient(rpc).get_metaplex_symbol(USDT_MINT) is None


def test_poll_fails_closed_when_cursor_window_is_exceeded(store):
    client = FakeSolanaClient(
        signatures=[{"signature": "s9"}, {"signature": "s8"}],
        transactions={"s9": transaction(), "s8": transaction()},
    )
    poller = make_poller(store, client, signature_limit=2, max_pages_per_poll=1)
    source = poller.source_for(TOKEN_PROGRAM)
    store.set_cursor(source, "s1")

    def paged(program, *, limit, before=None):
        return [{"signature": "s9"}, {"signature": "s8"}]

    client.get_signatures = paged
    with pytest.raises(ChainError) as info:
        poller.poll(now=1_700_000_000)
    assert "refusing to advance" in str(info.value)
    assert store.get_cursor(source) == "s1"
    assert client.transaction_calls == []
