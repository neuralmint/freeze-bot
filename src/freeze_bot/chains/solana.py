"""Solana SPL Token / Token-2022 freezeAccount monitoring.

Freezes are parsed from both outer and inner ``jsonParsed`` instructions.
Failed transactions are ignored, duplicate signatures are safe, and the
amount is taken from the transaction's pre/post token balances when present
(otherwise ``getTokenAccountBalance`` is queried).  Symbol metadata comes from
a verified registry for USDT/USDC and from Metaplex metadata for other mints.
"""

from __future__ import annotations

import base64
import struct
import time
from dataclasses import dataclass
from typing import Any, Mapping, Protocol, Sequence

from ..errors import ChainError
from ..jsonrpc import JsonRpcClient
from ..models import FreezeEvent, PollResult
from ..state import StateStore
from ..utils import iso_from_millis

TOKEN_PROGRAM = "TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA"
TOKEN_2022_PROGRAM = "TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb"
METAPLEX_PROGRAM = "metaqbxxUerdq28cj1RbAWkYQm3ybzjb6a8bt518x1s"

KNOWN_MINTS: dict[str, tuple[str, int]] = {
    "Es9vMFrzaCERmJfrF4H2FYD4KCoNkY11McCe8BenwNYB": ("USDT", 6),
    "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v": ("USDC", 6),
}


class SolanaClientProtocol(Protocol):
    def get_signatures(
        self, program: str, *, limit: int, before: str | None = None
    ) -> list[dict[str, Any]]: ...

    def get_transaction(self, signature: str) -> dict[str, Any] | None: ...

    def get_token_account_balance(self, account: str) -> dict[str, Any] | None: ...

    def get_mint_info(self, mint: str) -> dict[str, Any] | None: ...

    def get_metaplex_symbol(self, mint: str) -> str | None: ...


class SolanaClient:
    def __init__(self, rpc: JsonRpcClient) -> None:
        self.rpc = rpc

    def get_signatures(
        self, program: str, *, limit: int, before: str | None = None
    ) -> list[dict[str, Any]]:
        options: dict[str, Any] = {"limit": limit, "commitment": "confirmed"}
        if before:
            options["before"] = before
        result = self.rpc.call("getSignaturesForAddress", [program, options])
        if not isinstance(result, list):
            raise ChainError("getSignaturesForAddress returned a non-list")
        return result

    def get_transaction(self, signature: str) -> dict[str, Any] | None:
        result = self.rpc.call(
            "getTransaction",
            [
                signature,
                {
                    "encoding": "jsonParsed",
                    "commitment": "confirmed",
                    "maxSupportedTransactionVersion": 0,
                },
            ],
        )
        if result is not None and not isinstance(result, dict):
            raise ChainError("getTransaction returned a non-object")
        return result

    def get_token_account_balance(self, account: str) -> dict[str, Any] | None:
        result = self.rpc.call(
            "getTokenAccountBalance", [account, {"commitment": "confirmed"}]
        )
        if not isinstance(result, dict):
            return None
        value = result.get("value")
        return value if isinstance(value, dict) else None

    def get_mint_info(self, mint: str) -> dict[str, Any] | None:
        result = self.rpc.call(
            "getAccountInfo", [mint, {"encoding": "jsonParsed", "commitment": "confirmed"}]
        )
        if not isinstance(result, dict):
            return None
        value = result.get("value")
        if not isinstance(value, dict):
            return None
        data = value.get("data") or {}
        if isinstance(data, dict):
            parsed = data.get("parsed") or {}
            info = parsed.get("info") if isinstance(parsed, dict) else None
            return info if isinstance(info, dict) else None
        return None

    def get_metaplex_symbol(self, mint: str) -> str | None:
        result = self.rpc.call(
            "getProgramAccounts",
            [
                METAPLEX_PROGRAM,
                {
                    "encoding": "base64",
                    "commitment": "confirmed",
                    "filters": [
                        {"dataSize": 679},
                        {"memcmp": {"offset": 33, "bytes": mint}},
                    ],
                },
            ],
        )
        if not isinstance(result, list):
            return None
        for item in result:
            account = item.get("account") if isinstance(item, dict) else None
            if not isinstance(account, dict):
                continue
            data = account.get("data")
            if not isinstance(data, list) or len(data) < 1:
                continue
            try:
                raw = base64.b64decode(data[0])
            except Exception:
                continue
            symbol = parse_metaplex_symbol(raw, mint)
            if symbol:
                return symbol
        return None


def parse_metaplex_symbol(raw: bytes, mint: str) -> str | None:
    """Parse ``name``/``symbol`` from a Metaplex Metadata v1 account."""

    if len(raw) < 65:
        return None
    try:
        expected_mint = bytes(_decode_pubkey(mint))
    except (ValueError, IndexError):
        return None
    if raw[33:65] != expected_mint:
        return None

    def read_string(offset: int) -> tuple[str, int]:
        if offset + 4 > len(raw):
            return "", offset
        length = struct.unpack_from("<I", raw, offset)[0]
        if length > 512 or offset + 4 + length > len(raw):
            return "", offset
        value = raw[offset + 4 : offset + 4 + length].decode("utf-8", "replace")
        return value.split("\x00", 1)[0].strip(), offset + 4 + length

    _name, offset = read_string(65)
    symbol, _ = read_string(offset)
    return symbol or None


def _decode_pubkey(value: str) -> bytes:
    alphabet = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
    number = 0
    for char in value:
        number = number * 58 + alphabet.index(char)
    raw = number.to_bytes(32, "big")
    return raw


def _account_keys(transaction: Mapping[str, Any]) -> list[str]:
    message = ((transaction.get("transaction") or {}).get("message") or {})
    keys: list[str] = []
    for item in message.get("accountKeys") or []:
        if isinstance(item, str):
            keys.append(item)
        elif isinstance(item, dict):
            keys.append(str(item.get("pubkey") or ""))
    return keys


def _token_balances(transaction: Mapping[str, Any]) -> list[dict[str, Any]]:
    meta = transaction.get("meta") or {}
    balances: list[dict[str, Any]] = []
    # Prefer the post-transaction balance: it is the amount frozen after any
    # instructions in the same transaction.
    for key in ("postTokenBalances", "preTokenBalances"):
        values = meta.get(key) or []
        if isinstance(values, list):
            balances.extend(value for value in values if isinstance(value, dict))
    return balances


def iter_parsed_instructions(
    transaction: Mapping[str, Any],
) -> list[tuple[str, int, Mapping[str, Any]]]:
    """Yield ``(location, ordinal, instruction)`` for outer and inner ixs."""

    message = ((transaction.get("transaction") or {}).get("message") or {})
    result: list[tuple[str, int, Mapping[str, Any]]] = []
    for index, instruction in enumerate(message.get("instructions") or []):
        if isinstance(instruction, dict):
            result.append((f"outer:{index}", index, instruction))
    meta = transaction.get("meta") or {}
    outer_count = len(message.get("instructions") or [])
    for inner_index, group in enumerate(meta.get("innerInstructions") or []):
        if not isinstance(group, dict):
            continue
        for index, instruction in enumerate(group.get("instructions") or []):
            if isinstance(instruction, dict):
                ordinal = outer_count + inner_index * 1000 + index
                result.append((f"inner:{inner_index}:{index}", ordinal, instruction))
    return result


@dataclass(frozen=True)
class _ResolvedToken:
    amount_raw: int | None
    decimals: int | None
    owner: str | None
    symbol: str | None


class SolanaPoller:
    def __init__(
        self,
        *,
        config: Any,
        client: SolanaClientProtocol,
        store: StateStore,
        adapters: Sequence[str],
        clock: Any = time.time,
    ) -> None:
        self.config = config
        self.client = client
        self.store = store
        self.adapters = tuple(adapters)
        self.clock = clock
        self._symbol_cache: dict[str, str | None] = {}

    @property
    def name(self) -> str:
        return "solana"

    @staticmethod
    def source_for(program: str) -> str:
        return f"solana:{program}"

    def poll(self, now: float | None = None) -> list[PollResult]:
        timestamp = self.clock() if now is None else now
        results: list[PollResult] = []
        errors: list[str] = []
        for program in self.config.programs:
            try:
                results.append(self._poll_program(program, timestamp))
            except Exception as exc:
                errors.append(f"{program}: {type(exc).__name__}: {exc}")
                self.store.set_source_status(
                    self.source_for(program),
                    ok=False,
                    error=f"{type(exc).__name__}: {exc}",
                    now=timestamp,
                )
        if errors:
            raise ChainError("; ".join(errors))
        return results

    def _poll_program(self, program: str, now: float) -> PollResult:
        source = self.source_for(program)
        cursor = self.store.get_cursor(source)
        signatures, has_more = self._collect_signatures(program, cursor)
        if has_more:
            raise ChainError(
                "signature cursor fell outside the pagination window for "
                f"{program}; refusing to advance (increase "
                "SOLANA_MAX_PAGES_PER_POLL / SOLANA_SIGNATURE_LIMIT or reduce "
                "POLL_INTERVAL)"
            )
        if cursor is None and int(self.config.initial_transactions) == 0:
            if signatures:
                self.store.set_cursor(source, signatures[0]["signature"], now=now)
            self.store.set_source_status(source, ok=True, now=now)
            return PollResult(
                source=source,
                events_found=0,
                cursor=signatures[0]["signature"] if signatures else None,
                has_more=False,
            )

        events_found = 0
        for item in reversed(signatures):
            signature = str(item.get("signature") or "")
            if not signature:
                continue
            if item.get("err") is not None:
                self.store.record_events(
                    [], source=source, cursor=signature, adapters=self.adapters, now=now
                )
                continue
            transaction = self.client.get_transaction(signature)
            if transaction is None:
                raise ChainError(f"transaction not available yet: {signature}")
            events = self.parse_transaction(signature, transaction)
            inserted = self.store.record_events(
                events,
                source=source,
                cursor=signature,
                adapters=self.adapters,
                now=now,
            )
            events_found += inserted
        if not signatures:
            self.store.set_source_status(source, ok=True, now=now)
        return PollResult(
            source=source,
            events_found=events_found,
            cursor=signatures[-1]["signature"] if signatures else cursor,
            has_more=has_more,
        )

    def _collect_signatures(
        self, program: str, cursor: str | None
    ) -> tuple[list[dict[str, Any]], bool]:
        limit = min(1000, int(self.config.signature_limit))
        collected: list[dict[str, Any]] = []
        before: str | None = None
        pages = 0
        found_cursor = cursor is None
        while pages < int(self.config.max_pages_per_poll):
            batch = self.client.get_signatures(program, limit=limit, before=before)
            if not batch:
                break
            if cursor is None and int(self.config.initial_transactions) == 0:
                # Baseline only: no need to walk pages just to record the tip.
                return batch[:1], False
            if cursor is not None:
                for item in batch:
                    if item.get("signature") == cursor:
                        found_cursor = True
                        break
                    collected.append(item)
                if found_cursor:
                    break
            else:
                collected.extend(batch)
                if pages == 0 and int(self.config.initial_transactions) > 0:
                    # The first page is newest-first; keep only the configured
                    # small startup backfill window.
                    collected = collected[: int(self.config.initial_transactions)]
                    pages += 1
                    break
            pages += 1
            if len(batch) < limit:
                break
            next_before = str(batch[-1].get("signature") or "")
            if not next_before or next_before == before:
                break
            before = next_before
        has_more = (
            cursor is not None and not found_cursor and bool(collected)
        )
        return collected, has_more

    def parse_transaction(
        self, signature: str, transaction: Mapping[str, Any]
    ) -> list[FreezeEvent]:
        meta = transaction.get("meta") or {}
        if meta.get("err") is not None:
            return []
        block_time = transaction.get("blockTime")
        occurred_at = iso_from_millis(int(block_time) * 1000) if block_time else None
        keys = _account_keys(transaction)
        balances = _token_balances(transaction)
        events: list[FreezeEvent] = []
        for location, ordinal, instruction in iter_parsed_instructions(transaction):
            program = str(
                instruction.get("programId") or instruction.get("program") or ""
            )
            if program not in (TOKEN_PROGRAM, TOKEN_2022_PROGRAM):
                continue
            parsed = instruction.get("parsed")
            if not isinstance(parsed, dict) or parsed.get("type") != "freezeAccount":
                continue
            info = parsed.get("info") or {}
            if not isinstance(info, dict):
                info = {}
            account = str(info.get("account") or info.get("tokenAccount") or "")
            mint = str(info.get("mint") or "")
            if not account or not mint:
                continue
            resolved = self._resolve_token(transaction, keys, balances, account, mint)
            symbol = resolved.symbol or KNOWN_MINTS.get(mint, ("UNKNOWN", 0))[0]
            decimals = (
                resolved.decimals
                if resolved.decimals is not None
                else KNOWN_MINTS.get(mint, ("UNKNOWN", 0))[1]
            )
            amount_raw = resolved.amount_raw
            # Never render base units with an assumed scale: an unknown mint
            # without decimals is reported as an unknown amount instead.
            if resolved.decimals is None and mint not in KNOWN_MINTS:
                amount_raw = None
            events.append(
                FreezeEvent(
                    event_id=f"solana:{signature}:{location}",
                    chain="solana",
                    kind="freeze",
                    contract=mint,
                    tx_hash=signature,
                    block_number=transaction.get("slot"),
                    log_index=ordinal,
                    occurred_at=occurred_at,
                    address=resolved.owner or account,
                    symbol=symbol,
                    decimals=decimals,
                    amount_raw=amount_raw,
                    extra={
                        "token_account": account,
                        "owner": resolved.owner,
                        "freeze_authority": info.get("freezeAuthority")
                        or info.get("authority"),
                        "program": program,
                        "instruction": location,
                    },
                )
            )
        return events

    def _resolve_token(
        self,
        transaction: Mapping[str, Any],
        keys: list[str],
        balances: list[dict[str, Any]],
        account: str,
        mint: str,
    ) -> _ResolvedToken:
        amount_raw: int | None = None
        decimals: int | None = None
        owner: str | None = None
        try:
            account_index = keys.index(account)
        except ValueError:
            account_index = None
        for entry in balances:
            if account_index is not None and entry.get("accountIndex") == account_index:
                if str(entry.get("mint") or "") not in ("", mint):
                    continue
                amount = (entry.get("uiTokenAmount") or {}).get("amount")
                if amount not in (None, ""):
                    try:
                        amount_raw = int(amount)
                    except (TypeError, ValueError):
                        amount_raw = None
                dec = (entry.get("uiTokenAmount") or {}).get("decimals")
                if dec is not None:
                    try:
                        decimals = int(dec)
                    except (TypeError, ValueError):
                        decimals = None
                owner = str(entry.get("owner") or "") or None
                if amount_raw is not None and decimals is not None:
                    break

        if amount_raw is None or decimals is None:
            try:
                value = self.client.get_token_account_balance(account)
            except Exception:
                value = None
            if value:
                token_amount = value.get("uiTokenAmount") or value
                amount = token_amount.get("amount")
                if amount_raw is None and amount not in (None, ""):
                    try:
                        amount_raw = int(amount)
                    except (TypeError, ValueError):
                        pass
                dec = token_amount.get("decimals")
                if decimals is None and dec is not None:
                    try:
                        decimals = int(dec)
                    except (TypeError, ValueError):
                        pass
                owner = owner or (str(value.get("owner") or "") or None)

        if decimals is None:
            try:
                info = self.client.get_mint_info(mint)
            except Exception:
                info = None
            if info and info.get("decimals") is not None:
                try:
                    decimals = int(info["decimals"])
                except (TypeError, ValueError):
                    decimals = None

        if mint in KNOWN_MINTS:
            symbol: str | None = KNOWN_MINTS[mint][0]
        elif mint in self._symbol_cache:
            symbol = self._symbol_cache[mint]
        else:
            try:
                symbol = self.client.get_metaplex_symbol(mint)
            except Exception:
                symbol = None
            if symbol:
                symbol = symbol.upper()[:20]
            self._symbol_cache[mint] = symbol
        return _ResolvedToken(amount_raw, decimals, owner, symbol)
