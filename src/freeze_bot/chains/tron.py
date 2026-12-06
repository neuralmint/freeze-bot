"""Tron TRC-20 USDT blacklist and destruction monitoring.

TronGrid ``/v1/contracts/{contract}/events`` returns decoded events.  Freeze
notifications are keyed by transaction id + event index, never by address, so
repeated scans and pagination boundaries cannot duplicate a post.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any, Mapping, Protocol, Sequence

from ..errors import ChainError, HttpTransportError
from ..http import HttpClient, HttpResponse, url_with_query
from ..models import FreezeEvent, PollResult
from ..ratelimit import NoopLimiter
from ..state import StateStore
from ..utils import iso_from_millis, tron_address_to_base58, tron_address_to_hex

TRON_USDT = "TR7NHqjeKQxGTCi8q8ZY4pL8otSzgjLj6t"


@dataclass(frozen=True)
class TronEventSpec:
    name: str
    kind: str
    address_keys: tuple[str, ...]
    amount_key: str | None = None


TRON_USDT_EVENTS: tuple[TronEventSpec, ...] = (
    TronEventSpec(
        name="AddedBlackList", kind="blacklist", address_keys=("_user", "user")
    ),
    TronEventSpec(
        name="DestroyedBlackFunds",
        kind="destroy",
        address_keys=("_blackListedUser", "blackListedUser"),
        amount_key="_balance",
    ),
)


class TronClientProtocol(Protocol):
    def get_events(
        self,
        contract: str,
        event_name: str,
        *,
        since_ms: int,
        limit: int,
        fingerprint: str | None = None,
    ) -> tuple[list[dict[str, Any]], str | None]: ...

    def balance_of(self, contract: str, holder: str) -> int: ...


class TronClient:
    def __init__(
        self,
        base_url: str,
        *,
        api_key: str = "",
        http: HttpClient | None = None,
        limiter: Any = None,
        timeout: float = 30.0,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.http = http or HttpClient(timeout=timeout)
        self.limiter = limiter or NoopLimiter()

    def _headers(self) -> dict[str, str]:
        return {"TRON-PRO-API-KEY": self.api_key} if self.api_key else {}

    def get_events(
        self,
        contract: str,
        event_name: str,
        *,
        since_ms: int,
        limit: int,
        fingerprint: str | None = None,
    ) -> tuple[list[dict[str, Any]], str | None]:
        url = url_with_query(
            f"{self.base_url}/v1/contracts/{contract}/events",
            {
                "event_name": event_name,
                "min_block_timestamp": since_ms,
                "only_confirmed": "true",
                "order_by": "block_timestamp,asc",
                "limit": limit,
                "fingerprint": fingerprint,
            },
        )
        self.limiter.acquire()
        try:
            response = self.http.get_json(url, headers=self._headers())
        except HttpTransportError as exc:
            raise ChainError(f"TronGrid transport error: {exc}") from exc
        payload = self._payload(response)
        if payload.get("success") is False or payload.get("Error"):
            raise ChainError(f"TronGrid error: {payload.get('Error') or payload}")
        data = payload.get("data") or []
        if not isinstance(data, list):
            raise ChainError("TronGrid data is not a list")
        meta = payload.get("meta") or {}
        next_fingerprint = meta.get("fingerprint") if isinstance(meta, dict) else None
        return data, next_fingerprint

    def balance_of(self, contract: str, holder: str) -> int:
        try:
            text = tron_address_to_hex(holder)
        except ValueError as exc:
            raise ChainError(f"invalid Tron holder address: {holder}") from exc
        parameter = ("0" * 24) + text
        self.limiter.acquire()
        try:
            response = self.http.post_json(
                f"{self.base_url}/wallet/triggerconstantcontract",
                {
                    "owner_address": contract,
                    "contract_address": contract,
                    "function_selector": "balanceOf(address)",
                    "parameter": parameter,
                    "visible": True,
                },
                headers=self._headers(),
            )
        except HttpTransportError as exc:
            raise ChainError(f"Tron constant-call transport error: {exc}") from exc
        payload = self._payload(response)
        result = payload.get("result") or {}
        if not isinstance(result, dict) or not result.get("result"):
            raise ChainError(f"Tron constant call rejected: {payload.get('result')!r}")
        values = payload.get("constant_result") or []
        if not values or not values[0]:
            return 0
        try:
            return int(values[0], 16)
        except (TypeError, ValueError) as exc:
            raise ChainError(f"invalid Tron constant result: {values[0]!r}") from exc

    @staticmethod
    def _payload(response: HttpResponse) -> dict[str, Any]:
        if response.status < 200 or response.status >= 300:
            raise ChainError(f"TronGrid HTTP {response.status}")
        try:
            payload = response.json()
        except ValueError as exc:
            raise ChainError("TronGrid returned invalid JSON") from exc
        if not isinstance(payload, dict):
            raise ChainError("TronGrid returned a non-object")
        return payload


def decode_tron_event(
    item: Mapping[str, Any],
    spec: TronEventSpec,
    contract: str = TRON_USDT,
) -> FreezeEvent | None:
    if str(item.get("event_name") or "") != spec.name:
        return None
    result = item.get("result") or {}
    if not isinstance(result, dict):
        return None
    raw_address = ""
    for key in spec.address_keys:
        if result.get(key):
            raw_address = str(result[key])
            break
    if not raw_address:
        # Some nodes return positional values under "0".
        value = result.get("0")
        raw_address = str(value) if value else ""
    address = tron_address_to_base58(raw_address)
    if not address:
        return None

    amount_raw: int | None = None
    if spec.amount_key is not None:
        value = result.get(spec.amount_key)
        if value not in (None, ""):
            try:
                text = str(value)
                amount_raw = int(text, 16) if text.lower().startswith("0x") else int(text)
            except (TypeError, ValueError):
                amount_raw = None

    txid = str(item.get("transaction_id") or "")
    try:
        event_index = int(item.get("event_index", 0) or 0)
    except (TypeError, ValueError):
        event_index = 0
    block_number = item.get("block_number")
    block_timestamp = item.get("block_timestamp")
    return FreezeEvent(
        event_id=(
            f"tron:{contract.lower()}:{txid}:{event_index}:{spec.name}:{address.lower()}"
        ),
        chain="tron",
        kind=spec.kind,
        contract=contract,
        tx_hash=txid,
        block_number=int(block_number) if block_number is not None else None,
        log_index=event_index,
        occurred_at=iso_from_millis(block_timestamp),
        address=address,
        symbol="USDT",
        decimals=6,
        amount_raw=amount_raw,
        extra={
            "event": spec.name,
            "token": contract,
            "block_timestamp": block_timestamp,
        },
    )


class TronPoller:
    def __init__(
        self,
        *,
        config: Any,
        client: TronClientProtocol,
        store: StateStore,
        adapters: Sequence[str],
        events: Sequence[TronEventSpec] = TRON_USDT_EVENTS,
        clock: Any = time.time,
    ) -> None:
        self.config = config
        self.client = client
        self.store = store
        self.adapters = tuple(adapters)
        self.events = tuple(events)
        self.clock = clock

    @property
    def name(self) -> str:
        return "tron:usdt"

    def source_for(self, spec: TronEventSpec) -> str:
        return f"tron:{self.config.usdt_contract}:{spec.name}"

    def poll(self, now: float | None = None) -> list[PollResult]:
        timestamp = self.clock() if now is None else now
        results: list[PollResult] = []
        errors: list[str] = []
        for spec in self.events:
            try:
                results.append(self._poll_event(spec, timestamp))
            except Exception as exc:
                errors.append(f"{spec.name}: {type(exc).__name__}: {exc}")
                self.store.set_source_status(
                    self.source_for(spec),
                    ok=False,
                    error=f"{type(exc).__name__}: {exc}",
                    now=timestamp,
                )
        if errors:
            raise ChainError("; ".join(errors))
        return results

    def _poll_event(self, spec: TronEventSpec, now: float) -> PollResult:
        source = self.source_for(spec)
        cursor_text = self.store.get_cursor(source)
        if cursor_text is None:
            since_ms = int((now - int(self.config.lookback_seconds)) * 1000)
        else:
            since_ms = int(cursor_text)

        events_found = 0
        newest_ms = since_ms
        fingerprint: str | None = None
        pages = 0
        has_more = False
        while pages < int(self.config.max_pages_per_poll):
            data, fingerprint = self.client.get_events(
                self.config.usdt_contract,
                spec.name,
                since_ms=since_ms,
                limit=int(self.config.page_limit),
                fingerprint=fingerprint,
            )
            if not data:
                break
            events: list[FreezeEvent] = []
            for item in data:
                event = decode_tron_event(item, spec, self.config.usdt_contract)
                if event is None:
                    continue
                if event.amount_raw is None:
                    event = self._with_balance(event)
                events.append(event)
                try:
                    newest_ms = max(newest_ms, int(item.get("block_timestamp") or 0))
                except (TypeError, ValueError):
                    pass
            inserted = self.store.record_events(
                events,
                source=source,
                cursor=str(newest_ms),
                adapters=self.adapters,
                now=now,
            )
            events_found += inserted
            pages += 1
            if len(data) < int(self.config.page_limit) or not fingerprint:
                break
        if pages >= int(self.config.max_pages_per_poll) and fingerprint:
            has_more = True
        if events_found == 0:
            self.store.set_source_status(source, ok=True, now=now)
        return PollResult(
            source=source, events_found=events_found, cursor=str(newest_ms), has_more=has_more
        )

    def _with_balance(self, event: FreezeEvent) -> FreezeEvent:
        try:
            amount = self.client.balance_of(self.config.usdt_contract, event.address)
            error = None
        except Exception as exc:
            amount = None
            error = f"{type(exc).__name__}: {exc}"
        extra = dict(event.extra)
        extra["amount_source"] = "balanceOf"
        if error:
            extra["amount_error"] = error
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
            amount_raw=amount,
            extra=extra,
        )
