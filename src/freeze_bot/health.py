"""Health/readiness endpoint and Prometheus-style counters."""

from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable

from .state import StateStore


class HealthState:
    def __init__(
        self,
        store: StateStore,
        *,
        stale_seconds: float = 300.0,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.store = store
        self.stale_seconds = stale_seconds
        self.clock = clock
        self.started_at = clock()
        self.last_loop_at: float | None = None
        self.last_loop_error: str | None = None
        self._lock = threading.Lock()

    def mark_loop(self, error: str | None = None) -> None:
        with self._lock:
            self.last_loop_at = self.clock()
            self.last_loop_error = error

    def snapshot(self) -> dict[str, Any]:
        now = self.clock()
        with self._lock:
            last_loop = self.last_loop_at
            loop_error = self.last_loop_error
        payload: dict[str, Any] = {
            "service": "freeze-interactions-bot",
            "status": "starting",
            "ok": False,
            "started_at": self.started_at,
            "last_loop_at": last_loop,
            "loop_age_seconds": (now - last_loop) if last_loop is not None else None,
            "last_loop_error": loop_error,
            "stale_after_seconds": self.stale_seconds,
        }
        try:
            health = self.store.health(now)
        except Exception as exc:
            payload.update(
                status="error",
                ok=False,
                database_error=f"{type(exc).__name__}: {exc}",
            )
            return payload
        payload["state"] = health
        if last_loop is None:
            payload["status"] = "starting"
            payload["ready"] = False
            return payload
        stale = now - last_loop > self.stale_seconds
        reasons: list[str] = []
        if stale:
            reasons.append("event loop is stale")
        if loop_error:
            reasons.append("last loop reported errors")
        if health["outbox"]["dead"] > 0:
            reasons.append("dead-letter notifications exist")
        never_succeeded = [
            source["source"]
            for source in health["sources"]
            if source["last_success_at"] is None
        ]
        if never_succeeded:
            reasons.append(
                "sources never succeeded: " + ", ".join(never_succeeded)
            )
        payload["ok"] = not stale
        payload["ready"] = payload["ok"] and not reasons
        payload["status"] = (
            "unhealthy"
            if not payload["ok"]
            else ("ok" if payload["ready"] else "degraded")
        )
        payload["degraded_reasons"] = reasons
        return payload

    def metrics(self) -> str:
        snapshot = self.snapshot()
        state = snapshot.get("state") or {}
        outbox = state.get("outbox") or {}
        lines = [
            "# HELP freeze_bot_events_total Freeze events persisted.",
            "# TYPE freeze_bot_events_total counter",
            f"freeze_bot_events_total {state.get('events', 0)}",
            "# HELP freeze_bot_outbox_notifications Delivery outbox rows by status.",
            "# TYPE freeze_bot_outbox_notifications gauge",
            f'freeze_bot_outbox_notifications{{status="pending"}} {outbox.get("pending", 0)}',
            f'freeze_bot_outbox_notifications{{status="dead"}} {outbox.get("dead", 0)}',
            f'freeze_bot_outbox_notifications{{status="sent"}} {outbox.get("sent", 0)}',
            "# HELP freeze_bot_loop_age_seconds Seconds since last completed loop.",
            "# TYPE freeze_bot_loop_age_seconds gauge",
            f"freeze_bot_loop_age_seconds {snapshot.get('loop_age_seconds') or 0}",
            "# HELP freeze_bot_healthy 1 when the service loop is fresh.",
            "# TYPE freeze_bot_healthy gauge",
            f"freeze_bot_healthy {1 if snapshot.get('ok') else 0}",
        ]
        return "\n".join(lines) + "\n"


class HealthHandler(BaseHTTPRequestHandler):
    server_version = "FreezeBotHealth/1.0"

    def _send(self, status: int, body: bytes, content_type: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:  # noqa: N802 - http.server API
        state: HealthState = self.server.health_state  # type: ignore[attr-defined]
        path = self.path.split("?", 1)[0]
        if path in ("/healthz", "/readyz"):
            payload = state.snapshot()
            healthy = payload.get("ready") if path == "/readyz" else payload.get("ok")
            self._send(
                200 if healthy else 503,
                json.dumps(payload, sort_keys=True).encode(),
                "application/json",
            )
            return
        if path == "/metrics":
            self._send(200, state.metrics().encode(), "text/plain; version=0.0.4")
            return
        self._send(404, b'{"error":"not found"}\n', "application/json")

    def log_message(self, format: str, *args: Any) -> None:
        # Keep container logs for the bot, not probe noise.
        return


class HealthServer:
    def __init__(self, host: str, port: int, state: HealthState) -> None:
        self.state = state
        self.httpd = ThreadingHTTPServer((host, port), HealthHandler)
        self.httpd.daemon_threads = True
        self.httpd.health_state = state  # type: ignore[attr-defined]
        self.thread: threading.Thread | None = None

    @property
    def port(self) -> int:
        return int(self.httpd.server_address[1])

    def start(self) -> None:
        self.thread = threading.Thread(
            target=self.httpd.serve_forever, name="freeze-bot-health", daemon=True
        )
        self.thread.start()

    def stop(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
        if self.thread:
            self.thread.join(timeout=5)
