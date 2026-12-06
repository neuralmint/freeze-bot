"""Durable event model shared by chain pollers, state and adapters."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Mapping

from .formatting import format_units


@dataclass(frozen=True)
class FreezeEvent:
    """One issuer-controlled freeze interaction.

    ``event_id`` is globally unique and stable across restarts.  Chain pollers
    construct it from the transaction plus log/instruction position, so a
    re-scan can never create a second notification.
    """

    event_id: str
    chain: str
    kind: str
    contract: str
    tx_hash: str
    block_number: int | None
    log_index: int | None
    occurred_at: str | None
    address: str
    symbol: str
    decimals: int
    amount_raw: int | None
    extra: Mapping[str, Any] = field(default_factory=dict)

    @property
    def amount_display(self) -> str | None:
        return format_units(self.amount_raw, self.decimals)

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["amount_raw"] = (
            str(self.amount_raw) if self.amount_raw is not None else None
        )
        payload["extra"] = dict(self.extra)
        return payload

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "FreezeEvent":
        raw = value.get("amount_raw")
        return cls(
            event_id=str(value["event_id"]),
            chain=str(value["chain"]),
            kind=str(value["kind"]),
            contract=str(value.get("contract", "")),
            tx_hash=str(value.get("tx_hash", "")),
            block_number=value.get("block_number"),
            log_index=value.get("log_index"),
            occurred_at=value.get("occurred_at"),
            address=str(value.get("address", "")),
            symbol=str(value.get("symbol", "UNKNOWN")),
            decimals=int(value.get("decimals", 0)),
            amount_raw=int(raw) if raw not in (None, "") else None,
            extra=dict(value.get("extra") or {}),
        )


@dataclass(frozen=True)
class PollResult:
    """Outcome of one poller invocation."""

    source: str
    events_found: int
    cursor: str | None
    has_more: bool = False
