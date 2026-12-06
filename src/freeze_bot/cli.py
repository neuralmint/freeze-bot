"""Command-line entrypoint and application assembly."""

from __future__ import annotations

import argparse
import json
import logging
import signal
import sys
import threading
from dataclasses import dataclass, replace
from typing import Any

from . import __version__
from .adapters.base import build_adapters
from .chains.evm import EvmPoller
from .chains.solana import SolanaClient, SolanaPoller
from .chains.tron import TronClient, TronPoller
from .config import Config
from .dispatcher import Dispatcher
from .errors import ConfigError
from .health import HealthServer, HealthState
from .http import HttpClient
from .jsonrpc import JsonRpcClient
from .ratelimit import TokenBucket
from .retry import RetryPolicy
from .service import FreezeBotService
from .state import StateStore

LOGGER = logging.getLogger("freeze_bot")


@dataclass
class Application:
    config: Config
    store: StateStore
    service: FreezeBotService
    health: HealthState

    def close(self) -> None:
        self.store.close()


def configure_logging(level: str) -> None:
    logging.basicConfig(
        level=getattr(logging, level.upper(), logging.INFO),
        format="%(asctime)sZ %(levelname)s %(name)s %(message)s",
        datefmt="%Y-%m-%dT%H:%M:%S",
        stream=sys.stderr,
    )
    logging.Formatter.converter = __import__("time").gmtime


def build_application(
    config: Config,
    *,
    http: HttpClient | None = None,
    clock: Any = None,
) -> Application:
    config.validate()
    store = StateStore(config.database_path)
    try:
        return _assemble_application(config, store, http=http, clock=clock)
    except BaseException:
        store.close()
        raise


def _assemble_application(
    config: Config,
    store: StateStore,
    *,
    http: HttpClient | None = None,
    clock: Any = None,
) -> Application:
    adapters = build_adapters(config.adapters, http=http)
    adapter_names = tuple(adapters.keys())

    import time

    clock_fn = clock or time.time
    policy = RetryPolicy(
        base_seconds=config.retry_base_seconds,
        cap_seconds=config.retry_cap_seconds,
        max_attempts=config.max_delivery_attempts,
    )
    limiters: dict[str, Any] = {}
    for name in adapter_names:
        rate = 1.0 if name in ("nostr", "twitter", "mastodon") else config.notify_rate_limit
        limiters[name] = TokenBucket(rate=rate, burst=max(1.0, rate))
    dispatcher = Dispatcher(
        store=store,
        adapters=adapters,
        policy=policy,
        limiters=limiters,
        dry_run=config.dry_run,
        clock=clock_fn,
        redact_secrets=config.secrets,
    )
    health = HealthState(
        store, stale_seconds=config.health_stale_seconds, clock=clock_fn
    )

    pollers: list[Any] = []
    http_client = http or HttpClient()
    if config.evm.enabled:
        rpc_limiter = TokenBucket(
            rate=config.rpc_rate_limit, burst=max(1.0, config.rpc_rate_limit)
        )
        rpc = JsonRpcClient(
            config.evm.rpc_url, http=http_client, limiter=rpc_limiter
        )
        pollers.append(
            EvmPoller(
                config=config.evm,
                rpc=rpc,
                store=store,
                adapters=adapter_names,
                clock=clock_fn,
            )
        )
    if config.tron.enabled:
        tron_limiter = TokenBucket(
            rate=config.rpc_rate_limit, burst=max(1.0, config.rpc_rate_limit)
        )
        client = TronClient(
            config.tron.api_url,
            api_key=config.tron.api_key,
            http=http_client,
            limiter=tron_limiter,
        )
        pollers.append(
            TronPoller(
                config=config.tron,
                client=client,
                store=store,
                adapters=adapter_names,
                clock=clock_fn,
            )
        )
    if config.solana.enabled:
        solana_limiter = TokenBucket(
            rate=config.rpc_rate_limit, burst=max(1.0, config.rpc_rate_limit)
        )
        rpc = JsonRpcClient(
            config.solana.rpc_url, http=http_client, limiter=solana_limiter
        )
        client = SolanaClient(rpc)
        pollers.append(
            SolanaPoller(
                config=config.solana,
                client=client,
                store=store,
                adapters=adapter_names,
                clock=clock_fn,
            )
        )

    service = FreezeBotService(
        pollers=pollers,
        dispatcher=dispatcher,
        store=store,
        health=health,
        poll_interval=config.poll_interval,
        clock=clock_fn,
        secrets=config.secrets,
    )
    return Application(config=config, store=store, service=service, health=health)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="freeze-bot",
        description="Notify the world when an issuer freezes someone's tokens.",
    )
    parser.add_argument("--version", action="version", version=__version__)
    parser.add_argument("--once", action="store_true", help="run one poll/drain and exit")
    parser.add_argument(
        "--check-config", action="store_true", help="validate configuration and exit"
    )
    parser.add_argument(
        "--retry-dead", action="store_true", help="requeue dead notifications and exit"
    )
    parser.add_argument("--database", help="override DATABASE_PATH")
    parser.add_argument("--poll-interval", type=float, help="override POLL_INTERVAL")
    parser.add_argument("--health-port", type=int, help="override HEALTH_PORT")
    parser.add_argument("--dry-run", action="store_true", help="do not call adapters")
    parser.add_argument("--log-level", help="override LOG_LEVEL")
    return parser


def _load_config(args: argparse.Namespace) -> Config:
    config = Config.from_env()
    changes: dict[str, Any] = {}
    if args.database:
        changes["database_path"] = args.database
    if args.poll_interval is not None:
        changes["poll_interval"] = args.poll_interval
    if args.health_port is not None:
        changes["health_port"] = args.health_port
    if args.dry_run:
        changes["dry_run"] = True
    if args.log_level:
        changes["log_level"] = args.log_level.upper()
    if changes:
        config = replace(config, **changes)
    config.validate()
    return config


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        config = _load_config(args)
    except ConfigError as exc:
        print(f"configuration error: {exc}", file=sys.stderr)
        return 2
    configure_logging(config.log_level)

    if args.check_config:
        print(json.dumps(config.summary(), indent=2, sort_keys=True))
        return 0

    try:
        app = build_application(config)
    except (ConfigError, ValueError) as exc:
        print(f"startup error: {exc}", file=sys.stderr)
        return 2

    if args.retry_dead:
        try:
            count = app.store.retry_dead()
            print(f"requeued {count} dead notification(s)")
        finally:
            app.close()
        return 0

    if args.once:
        try:
            result = app.service.run_once()
            payload = app.health.snapshot()
            payload["loop"] = {
                "polls": result.polls,
                "events_found": result.events_found,
                "errors": result.errors,
                "delivery": result.delivery.__dict__,
            }
            print(json.dumps(payload, indent=2, sort_keys=True))
            return 0 if not result.errors else 1
        finally:
            app.close()

    stop_event = threading.Event()

    def _stop(signum: int, frame: Any) -> None:  # noqa: ARG001
        LOGGER.info("received signal %s, stopping", signum)
        stop_event.set()

    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)

    health_server = HealthServer(
        config.health_host, config.health_port, app.health
    )
    health_server.start()
    LOGGER.info(
        "health endpoint listening on http://%s:%s/healthz",
        config.health_host,
        health_server.port,
    )
    try:
        app.service.run_forever(stop_event)
    finally:
        health_server.stop()
        app.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
