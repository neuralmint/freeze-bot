"""Durable SQLite state: dedupe, cursors, delivery outbox and health counters.

All event insertion, cursor advancement and outbox creation happen in a single
transaction.  A crash therefore either leaves the cursor untouched (the batch
will be re-read, deduped and retried) or leaves notifications durably queued.
"""

from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
from contextlib import contextmanager
from typing import Any, Iterable, Iterator, Sequence

from .models import FreezeEvent

SCHEMA_VERSION = 1

SCHEMA = """
CREATE TABLE IF NOT EXISTS schema_meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS events (
    event_id TEXT PRIMARY KEY,
    chain TEXT NOT NULL,
    kind TEXT NOT NULL,
    contract TEXT NOT NULL,
    tx_hash TEXT NOT NULL,
    block_number INTEGER,
    log_index INTEGER,
    occurred_at TEXT,
    address TEXT NOT NULL,
    symbol TEXT NOT NULL,
    decimals INTEGER NOT NULL,
    amount_raw TEXT,
    payload_json TEXT NOT NULL,
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_events_created ON events(created_at);
CREATE TABLE IF NOT EXISTS outbox (
    event_id TEXT NOT NULL REFERENCES events(event_id) ON DELETE CASCADE,
    adapter TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    attempts INTEGER NOT NULL DEFAULT 0,
    next_attempt_at REAL NOT NULL,
    last_error TEXT,
    sent_at REAL,
    PRIMARY KEY (event_id, adapter)
);
CREATE INDEX IF NOT EXISTS idx_outbox_due ON outbox(status, next_attempt_at);
CREATE TABLE IF NOT EXISTS deliveries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id TEXT NOT NULL,
    adapter TEXT NOT NULL,
    attempted_at REAL NOT NULL,
    ok INTEGER NOT NULL,
    error TEXT
);
CREATE TABLE IF NOT EXISTS cursors (
    source TEXT PRIMARY KEY,
    cursor TEXT NOT NULL,
    updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS source_status (
    source TEXT PRIMARY KEY,
    last_attempt_at REAL,
    last_success_at REAL,
    last_error TEXT
);
"""


class StateStore:
    def __init__(self, path: str) -> None:
        self.path = path
        if path != ":memory:":
            directory = os.path.dirname(os.path.abspath(path))
            if directory:
                os.makedirs(directory, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(
            path, check_same_thread=False, isolation_level=None, timeout=30.0
        )
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA synchronous=FULL")
            self._conn.execute("PRAGMA foreign_keys=ON")
            self._conn.execute("PRAGMA busy_timeout=30000")
            self._conn.executescript(SCHEMA)
            self._conn.execute(
                "INSERT OR REPLACE INTO schema_meta(key, value) VALUES('version', ?)",
                (str(SCHEMA_VERSION),),
            )

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    @contextmanager
    def _tx(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                yield self._conn
            except BaseException:
                self._conn.execute("ROLLBACK")
                raise
            else:
                self._conn.execute("COMMIT")

    def record_events(
        self,
        events: Sequence[FreezeEvent],
        *,
        source: str | None = None,
        cursor: str | None = None,
        adapters: Iterable[str] = (),
        now: float | None = None,
    ) -> int:
        """Atomically persist events, outbox rows and a cursor.

        Returns the number of newly inserted events.  Duplicate ``event_id``
        values never enqueue a second notification.
        """

        timestamp = time.time() if now is None else now
        adapter_list = tuple(dict.fromkeys(adapters))
        inserted = 0
        with self._tx() as conn:
            for event in events:
                payload = json.dumps(event.to_dict(), sort_keys=True, ensure_ascii=False)
                cursor_obj = conn.execute(
                    """
                    INSERT OR IGNORE INTO events(
                        event_id, chain, kind, contract, tx_hash, block_number,
                        log_index, occurred_at, address, symbol, decimals,
                        amount_raw, payload_json, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        event.event_id,
                        event.chain,
                        event.kind,
                        event.contract,
                        event.tx_hash,
                        event.block_number,
                        event.log_index,
                        event.occurred_at,
                        event.address,
                        event.symbol,
                        event.decimals,
                        str(event.amount_raw) if event.amount_raw is not None else None,
                        payload,
                        timestamp,
                    ),
                )
                if cursor_obj.rowcount != 1:
                    continue
                inserted += 1
                for adapter in adapter_list:
                    conn.execute(
                        """
                        INSERT OR IGNORE INTO outbox(
                            event_id, adapter, status, attempts, next_attempt_at
                        ) VALUES (?, ?, 'pending', 0, ?)
                        """,
                        (event.event_id, adapter, timestamp),
                    )
            if source and cursor is not None:
                conn.execute(
                    """
                    INSERT INTO cursors(source, cursor, updated_at) VALUES (?, ?, ?)
                    ON CONFLICT(source) DO UPDATE SET
                        cursor=excluded.cursor, updated_at=excluded.updated_at
                    """,
                    (source, str(cursor), timestamp),
                )
            if source:
                conn.execute(
                    """
                    INSERT INTO source_status(
                        source, last_attempt_at, last_success_at, last_error
                    ) VALUES (?, ?, ?, NULL)
                    ON CONFLICT(source) DO UPDATE SET
                        last_attempt_at=excluded.last_attempt_at,
                        last_success_at=excluded.last_success_at,
                        last_error=NULL
                    """,
                    (source, timestamp, timestamp),
                )
        return inserted

    def get_cursor(self, source: str) -> str | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT cursor FROM cursors WHERE source=?", (source,)
            ).fetchone()
        return None if row is None else str(row["cursor"])

    def set_cursor(self, source: str, cursor: str, now: float | None = None) -> None:
        timestamp = time.time() if now is None else now
        with self._tx() as conn:
            conn.execute(
                """
                INSERT INTO cursors(source, cursor, updated_at) VALUES (?, ?, ?)
                ON CONFLICT(source) DO UPDATE SET
                    cursor=excluded.cursor, updated_at=excluded.updated_at
                """,
                (source, str(cursor), timestamp),
            )

    def set_source_status(
        self,
        source: str,
        *,
        ok: bool,
        error: str | None = None,
        now: float | None = None,
    ) -> None:
        timestamp = time.time() if now is None else now
        with self._tx() as conn:
            conn.execute(
                """
                INSERT INTO source_status(
                    source, last_attempt_at, last_success_at, last_error
                ) VALUES (?, ?, ?, ?)
                ON CONFLICT(source) DO UPDATE SET
                    last_attempt_at=excluded.last_attempt_at,
                    last_success_at=CASE
                        WHEN excluded.last_success_at IS NULL
                        THEN source_status.last_success_at
                        ELSE excluded.last_success_at
                    END,
                    last_error=excluded.last_error
                """,
                (
                    source,
                    timestamp,
                    timestamp if ok else None,
                    None if ok else (error or "unknown error")[:2000],
                ),
            )

    def event_count(self) -> int:
        with self._lock:
            return int(self._conn.execute("SELECT COUNT(*) FROM events").fetchone()[0])

    def event_exists(self, event_id: str) -> bool:
        with self._lock:
            row = self._conn.execute(
                "SELECT 1 FROM events WHERE event_id=?", (event_id,)
            ).fetchone()
        return row is not None

    def get_event(self, event_id: str) -> FreezeEvent | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT payload_json FROM events WHERE event_id=?", (event_id,)
            ).fetchone()
        if row is None:
            return None
        return FreezeEvent.from_dict(json.loads(row["payload_json"]))

    def pending_due(
        self, now: float | None = None, limit: int = 100
    ) -> list[dict[str, Any]]:
        timestamp = time.time() if now is None else now
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT o.event_id, o.adapter, o.attempts, o.next_attempt_at,
                       e.payload_json
                FROM outbox o
                JOIN events e ON e.event_id = o.event_id
                WHERE o.status='pending' AND o.next_attempt_at <= ?
                ORDER BY o.next_attempt_at ASC, o.event_id ASC, o.adapter ASC
                LIMIT ?
                """,
                (timestamp, limit),
            ).fetchall()
        return [
            {
                "event_id": row["event_id"],
                "adapter": row["adapter"],
                "attempts": int(row["attempts"]),
                "next_attempt_at": float(row["next_attempt_at"]),
                "event": FreezeEvent.from_dict(json.loads(row["payload_json"])),
            }
            for row in rows
        ]

    def outbox_row(self, event_id: str, adapter: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM outbox WHERE event_id=? AND adapter=?",
                (event_id, adapter),
            ).fetchone()
        return None if row is None else dict(row)

    def mark_sent(
        self,
        event_id: str,
        adapter: str,
        *,
        now: float | None = None,
        detail: str | None = None,
    ) -> None:
        timestamp = time.time() if now is None else now
        with self._tx() as conn:
            conn.execute(
                """
                UPDATE outbox SET status='sent', sent_at=?, last_error=NULL,
                    attempts=attempts + 1
                WHERE event_id=? AND adapter=?
                """,
                (timestamp, event_id, adapter),
            )
            conn.execute(
                """
                INSERT INTO deliveries(event_id, adapter, attempted_at, ok, error)
                VALUES (?, ?, ?, 1, ?)
                """,
                (event_id, adapter, timestamp, detail),
            )

    def mark_failed(
        self,
        event_id: str,
        adapter: str,
        *,
        attempts: int,
        next_attempt_at: float,
        error: str,
        dead: bool,
        now: float | None = None,
    ) -> None:
        timestamp = time.time() if now is None else now
        status = "dead" if dead else "pending"
        with self._tx() as conn:
            conn.execute(
                """
                UPDATE outbox SET status=?, attempts=?, next_attempt_at=?,
                    last_error=?
                WHERE event_id=? AND adapter=?
                """,
                (status, attempts, next_attempt_at, error[:2000], event_id, adapter),
            )
            conn.execute(
                """
                INSERT INTO deliveries(event_id, adapter, attempted_at, ok, error)
                VALUES (?, ?, ?, 0, ?)
                """,
                (event_id, adapter, timestamp, error[:2000]),
            )

    def retry_dead(
        self, event_id: str | None = None, *, now: float | None = None
    ) -> int:
        """Operational escape hatch: requeue dead deliveries."""

        timestamp = time.time() if now is None else now
        with self._tx() as conn:
            if event_id:
                cursor = conn.execute(
                    """
                    UPDATE outbox SET status='pending', next_attempt_at=?,
                        attempts=0, last_error=NULL
                    WHERE status='dead' AND event_id=?
                    """,
                    (timestamp, event_id),
                )
            else:
                cursor = conn.execute(
                    """
                    UPDATE outbox SET status='pending', next_attempt_at=?,
                        attempts=0, last_error=NULL
                    WHERE status='dead'
                    """,
                    (timestamp,),
                )
            return int(cursor.rowcount)

    def health(self, now: float | None = None) -> dict[str, Any]:
        timestamp = time.time() if now is None else now
        with self._lock:
            counts = self._conn.execute(
                """
                SELECT
                  (SELECT COUNT(*) FROM events) AS events,
                  (SELECT COUNT(*) FROM outbox WHERE status='pending') AS pending,
                  (SELECT COUNT(*) FROM outbox WHERE status='sent') AS sent,
                  (SELECT COUNT(*) FROM outbox WHERE status='dead') AS dead,
                  (SELECT COUNT(*) FROM outbox
                     WHERE status='pending' AND next_attempt_at <= ?) AS due
                """,
                (timestamp,),
            ).fetchone()
            sources = self._conn.execute(
                """
                SELECT source, last_attempt_at, last_success_at, last_error
                FROM source_status ORDER BY source
                """
            ).fetchall()
        return {
            "events": int(counts["events"]),
            "outbox": {
                "pending": int(counts["pending"]),
                "due": int(counts["due"]),
                "sent": int(counts["sent"]),
                "dead": int(counts["dead"]),
            },
            "sources": [
                {
                    "source": row["source"],
                    "last_attempt_at": row["last_attempt_at"],
                    "last_success_at": row["last_success_at"],
                    "last_error": row["last_error"],
                }
                for row in sources
            ],
        }
