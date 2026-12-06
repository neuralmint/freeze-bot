"""Ethereum issuer-blacklist/freeze monitoring.

Verified constants (2026-12-06)
--------------------------------
USDT contract ``0xdAC17F958D2ee523a2206206994597C13D831ec7`` (6 decimals)
  * ``AddedBlackList(address)``           topic0 ``0x42e16015…819dc`` (non-indexed arg)
  * ``DestroyedBlackFunds(address,uint256)`` topic0 ``0x61e6e66b…698c6``

USDC contract ``0xA0b86991c6218b36c1d19D4a2e9Eb0cE3606eB48`` (6 decimals)
  * ``Blacklisted(address)``              topic0 ``0xffa4e618…b855`` (indexed arg)

The topic hashes are recomputed from the human signatures in
``tests/test_evm.py``, so an accidental constant edit fails the suite.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Mapping, Sequence

from ..errors import ChainError
from ..jsonrpc import JsonRpcClient, JsonRpcError
from ..models import FreezeEvent, PollResult
from ..state import StateStore
from ..utils import hex_to_int, iso_from_millis, strip_0x, word_to_address
from Crypto.Hash import keccak

def event_topic(signature: str) -> str:
    digest = keccak.new(digest_bits=256)
    digest.update(signature.encode())
    return "0x" + digest.hexdigest()


@dataclass(frozen=True)
class FreezeSpec:
    name: str
    kind: str
    address_word: int
    amount_word: int | None = None


@dataclass(frozen=True)
class EvmToken:
    address: str
    symbol: str
    decimals: int
    events: Mapping[str, FreezeSpec] = field(default_factory=dict)


ADDED_BLACKLIST = event_topic("AddedBlackList(address)")
DESTROYED_BLACK_FUNDS = event_topic("DestroyedBlackFunds(address,uint256)")
BLACKLISTED = event_topic("Blacklisted(address)")
UNBLACKLISTED = event_topic("UnBlacklisted(address)")

USDT_ETHEREUM = EvmToken(
    address="0xdAC17F958D2ee523a2206206994597C13D831ec7",
    symbol="USDT",
    decimals=6,
    events={
        ADDED_BLACKLIST: FreezeSpec("AddedBlackList", "blacklist", address_word=0),
        DESTROYED_BLACK_FUNDS: FreezeSpec(
            "DestroyedBlackFunds", "destroy", address_word=0, amount_word=1
        ),
    },
)

USDC_ETHEREUM = EvmToken(
    address="0xA0b86991c6218b36c1d19D4a2e9Eb0cE3606eB48",
    symbol="USDC",
    decimals=6,
    events={
        BLACKLISTED: FreezeSpec("Blacklisted", "blacklist", address_word=0),
    },
)

EVM_MAINNET_TOKENS: tuple[EvmToken, ...] = (USDT_ETHEREUM, USDC_ETHEREUM)


def decode_log(log: Mapping[str, Any], token: EvmToken, chain_id: int) -> FreezeEvent | None:
    """Decode a raw ``eth_getLogs`` entry for a known token.

    Returns ``None`` for unfreeze topics or removed/reorged logs.  USDT's
    ``AddedBlackList`` argument is *not* indexed while USDC's ``Blacklisted``
    argument is, so both layouts are handled.
    """

    if log.get("removed"):
        return None
    topics = [str(topic).lower() for topic in (log.get("topics") or [])]
    if not topics:
        return None
    spec = token.events.get(topics[0])
    if spec is None:
        return None
    data = strip_0x(str(log.get("data") or ""))
    words = [data[index : index + 64] for index in range(0, len(data), 64)]
    address_word = ""
    topic_address = False
    if len(topics) > 1:
        try:
            topic_address = int(topics[1], 16) != 0
        except ValueError:
            topic_address = False
    if topic_address:
        address_word = topics[1]
    elif spec.address_word < len(words):
        address_word = words[spec.address_word]
    address = word_to_address(address_word)
    if not address:
        return None

    amount_raw: int | None = None
    if spec.amount_word is not None and spec.amount_word < len(words):
        try:
            amount_raw = int(words[spec.amount_word], 16)
        except ValueError:
            amount_raw = None

    tx_hash = str(log.get("transactionHash") or "").lower()
    log_index = hex_to_int(log.get("logIndex"), 0) or 0
    block_number = hex_to_int(log.get("blockNumber"))
    event_id = f"evm:{chain_id}:{tx_hash}:{log_index}"
    return FreezeEvent(
        event_id=event_id,
        chain="ethereum",
        kind=spec.kind,
        contract=token.address,
        tx_hash=tx_hash,
        block_number=block_number,
        log_index=log_index,
        occurred_at=None,
        address=address,
        symbol=token.symbol,
        decimals=token.decimals,
        amount_raw=amount_raw,
        extra={
            "event": spec.name,
            "token": token.address,
            "block_hash": log.get("blockHash"),
            "transaction_index": hex_to_int(log.get("transactionIndex")),
        },
    )


class EvmPoller:
    """Polls ``eth_getLogs`` per token with per-token cursors."""

    def __init__(
        self,
        *,
        config: Any,
        rpc: JsonRpcClient,
        store: StateStore,
        adapters: Sequence[str],
        tokens: Sequence[EvmToken] = EVM_MAINNET_TOKENS,
        clock: Any = time.time,
    ) -> None:
        self.config = config
        self.rpc = rpc
        self.store = store
        self.adapters = tuple(adapters)
        self.tokens = tuple(tokens)
        self.clock = clock
        self._balance_cache: dict[tuple[str, str, int], int] = {}
        self._block_timestamp_cache: dict[int, str | None] = {}

    @property
    def name(self) -> str:
        return f"evm:{self.config.chain_name}"

    def source_for(self, token: EvmToken) -> str:
        return f"evm:{self.config.chain_name}:{token.address.lower()}"

    def poll(self, now: float | None = None) -> list[PollResult]:
        timestamp = self.clock() if now is None else now
        results: list[PollResult] = []
        errors: list[str] = []
        for token in self.tokens:
            try:
                results.append(self._poll_token(token, timestamp))
            except Exception as exc:  # isolate tokens; report after all tried
                errors.append(f"{token.symbol}: {type(exc).__name__}: {exc}")
                self.store.set_source_status(
                    self.source_for(token),
                    ok=False,
                    error=f"{type(exc).__name__}: {exc}",
                    now=timestamp,
                )
        if errors:
            raise ChainError("; ".join(errors))
        return results

    def _poll_token(self, token: EvmToken, now: float) -> PollResult:
        source = self.source_for(token)
        latest = int(self.rpc.call("eth_blockNumber", []), 16)
        safe_head = max(0, latest - int(self.config.confirmations))
        cursor = self.store.get_cursor(source)
        if cursor is None:
            if self.config.start_block is not None:
                from_block = int(self.config.start_block)
            else:
                from_block = max(0, safe_head - int(self.config.initial_lookback_blocks))
        else:
            from_block = int(cursor) + 1

        if from_block > safe_head:
            self.store.set_source_status(source, ok=True, now=now)
            return PollResult(source=source, events_found=0, cursor=cursor, has_more=False)

        events_found = 0
        chunk_range = max(1, int(self.config.block_range))
        current = from_block
        chunks = 0
        has_more = False
        while current <= safe_head and chunks < int(self.config.max_chunks_per_poll):
            to_block = min(safe_head, current + chunk_range - 1)
            try:
                logs = self._get_logs(token, current, to_block)
            except JsonRpcError as exc:
                if chunk_range > 1:
                    chunk_range = max(1, chunk_range // 2)
                    continue
                raise ChainError(f"eth_getLogs failed at block {current}: {exc}") from exc
            events: list[FreezeEvent] = []
            for log in logs:
                event = decode_log(log, token, int(self.config.chain_id))
                if event is None:
                    continue
                if event.amount_raw is None:
                    event = self._with_balance(event, token, now)
                event = self._with_timestamp(event)
                events.append(event)
            inserted = self.store.record_events(
                events,
                source=source,
                cursor=str(to_block),
                adapters=self.adapters,
                now=now,
            )
            events_found += inserted
            current = to_block + 1
            chunks += 1
        if current <= safe_head:
            has_more = True
        return PollResult(
            source=source,
            events_found=events_found,
            cursor=str(current - 1),
            has_more=has_more,
        )

    def _get_logs(
        self, token: EvmToken, from_block: int, to_block: int
    ) -> list[dict[str, Any]]:
        result = self.rpc.call(
            "eth_getLogs",
            [
                {
                    "address": token.address,
                    "fromBlock": hex(from_block),
                    "toBlock": hex(to_block),
                    "topics": [list(token.events.keys())],
                }
            ],
        )
        if not isinstance(result, list):
            raise ChainError("eth_getLogs returned a non-list result")
        return result

    def _with_balance(self, event: FreezeEvent, token: EvmToken, now: float) -> FreezeEvent:
        block = event.block_number or 0
        key = (token.address.lower(), event.address.lower(), block)
        if key not in self._balance_cache:
            self._balance_cache[key] = self.balance_of(
                token.address, event.address, block
            )
        raw = self._balance_cache[key]
        return FreezeEvent(
            event_id=event.event_id,
            chain=event.chain,
            kind=event.kind,
            contract=event.contract,
            tx_hash=event.tx_hash,
            block_number=event.block_number,
            log_index=event.log_index,
            occurred_at=event.occurred_at,
            address=event.address,
            symbol=event.symbol,
            decimals=event.decimals,
            amount_raw=raw,
            extra={**dict(event.extra), "amount_source": "balanceOf_at_block"},
        )

    def _with_timestamp(self, event: FreezeEvent) -> FreezeEvent:
        block = event.block_number
        if block is None:
            return event
        if block not in self._block_timestamp_cache:
            self._block_timestamp_cache[block] = self._block_time(block)
        occurred = self._block_timestamp_cache[block]
        if not occurred:
            return event
        return FreezeEvent(
            event_id=event.event_id,
            chain=event.chain,
            kind=event.kind,
            contract=event.contract,
            tx_hash=event.tx_hash,
            block_number=event.block_number,
            log_index=event.log_index,
            occurred_at=occurred,
            address=event.address,
            symbol=event.symbol,
            decimals=event.decimals,
            amount_raw=event.amount_raw,
            extra=dict(event.extra),
        )

    def _block_time(self, block: int) -> str | None:
        try:
            result = self.rpc.call("eth_getBlockByNumber", [hex(block), False])
        except Exception:
            # A timestamp is useful metadata, never a reason to lose the event.
            return None
        if not isinstance(result, dict):
            return None
        timestamp = hex_to_int(result.get("timestamp"))
        if timestamp is None:
            return None
        return iso_from_millis(timestamp * 1000)

    def balance_of(self, token_address: str, holder: str, block: int) -> int:
        data = "0x70a08231" + ("0" * 24) + strip_0x(holder).lower().rjust(40, "0")
        try:
            result = self.rpc.call(
                "eth_call",
                [{"to": token_address, "data": data}, hex(block)],
            )
        except JsonRpcError as exc:
            raise ChainError(f"balanceOf failed for {holder} at block {block}: {exc}") from exc
        if not isinstance(result, str) or not result.startswith("0x"):
            raise ChainError(f"invalid balanceOf result for {holder}: {result!r}")
        if result == "0x":
            return 0
        try:
            return int(result, 16)
        except ValueError as exc:
            raise ChainError(f"invalid balanceOf result for {holder}: {result!r}") from exc
