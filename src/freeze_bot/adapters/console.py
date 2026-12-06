"""Console adapter: keeps a human-readable audit trail in container logs."""

from __future__ import annotations

import sys

from ..models import FreezeEvent


class ConsoleAdapter:
    name = "console"

    def __init__(self, stream=None) -> None:
        self.stream = stream or sys.stdout

    def send(self, event: FreezeEvent, text: str) -> None:
        print(
            f"[freeze] {text} | chain={event.chain} tx={event.tx_hash} "
            f"address={event.address} event_id={event.event_id}",
            file=self.stream,
            flush=True,
        )
