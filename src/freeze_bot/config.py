"""Environment-driven configuration.

Only the standard library is used.  Every setting has a documented default in
``.env.example`` and is validated before the service starts.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field, replace
from typing import Any, Mapping

from .errors import ConfigError

TRUE_VALUES = {"1", "true", "yes", "on"}
FALSE_VALUES = {"0", "false", "no", "off", ""}


def _bool(env: Mapping[str, str], key: str, default: bool) -> bool:
    raw = env.get(key)
    if raw is None:
        return default
    value = raw.strip().lower()
    if value in TRUE_VALUES:
        return True
    if value in FALSE_VALUES:
        return False
    raise ConfigError(f"{key} must be a boolean, got {raw!r}")


def _int(env: Mapping[str, str], key: str, default: int, minimum: int | None = None) -> int:
    raw = env.get(key, "")
    if raw == "":
        return default
    try:
        value = int(raw)
    except ValueError as exc:
        raise ConfigError(f"{key} must be an integer, got {raw!r}") from exc
    if minimum is not None and value < minimum:
        raise ConfigError(f"{key} must be >= {minimum}, got {value}")
    return value


def _float(
    env: Mapping[str, str], key: str, default: float, minimum: float | None = None
) -> float:
    raw = env.get(key, "")
    if raw == "":
        return default
    try:
        value = float(raw)
    except ValueError as exc:
        raise ConfigError(f"{key} must be a number, got {raw!r}") from exc
    if minimum is not None and value < minimum:
        raise ConfigError(f"{key} must be >= {minimum}, got {value}")
    return value


def _text(env: Mapping[str, str], key: str, default: str = "") -> str:
    return (env.get(key) or default).strip()


def _csv(value: str) -> tuple[str, ...]:
    return tuple(item.strip() for item in value.split(",") if item.strip())


@dataclass(frozen=True)
class EvmConfig:
    enabled: bool = True
    chain_name: str = "ethereum"
    chain_id: int = 1
    rpc_url: str = "https://ethereum-rpc.publicnode.com"
    confirmations: int = 12
    block_range: int = 2_000
    initial_lookback_blocks: int = 50
    max_chunks_per_poll: int = 10
    start_block: int | None = None


@dataclass(frozen=True)
class TronConfig:
    enabled: bool = True
    api_url: str = "https://api.trongrid.io"
    api_key: str = ""
    usdt_contract: str = "TR7NHqjeKQxGTCi8q8ZY4pL8otSzgjLj6t"
    lookback_seconds: int = 3_600
    page_limit: int = 200
    max_pages_per_poll: int = 10


@dataclass(frozen=True)
class SolanaConfig:
    enabled: bool = True
    rpc_url: str = "https://api.mainnet-beta.solana.com"
    programs: tuple[str, ...] = (
        "TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA",
        "TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb",
    )
    signature_limit: int = 250
    max_pages_per_poll: int = 10
    initial_transactions: int = 25


@dataclass(frozen=True)
class WebhookConfig:
    url: str = ""
    secret: str = ""

    @property
    def enabled(self) -> bool:
        return bool(self.url)


@dataclass(frozen=True)
class TelegramConfig:
    token: str = ""
    chat_id: str = ""
    api_base: str = "https://api.telegram.org"

    @property
    def enabled(self) -> bool:
        return bool(self.token and self.chat_id)


@dataclass(frozen=True)
class MatrixConfig:
    homeserver: str = ""
    access_token: str = ""
    room_id: str = ""

    @property
    def enabled(self) -> bool:
        return bool(self.homeserver and self.access_token and self.room_id)


@dataclass(frozen=True)
class NostrConfig:
    private_key: str = ""
    relays: tuple[str, ...] = ()
    timeout: float = 10.0

    @property
    def enabled(self) -> bool:
        return bool(self.private_key and self.relays)


@dataclass(frozen=True)
class MastodonConfig:
    instance_url: str = ""
    access_token: str = ""
    visibility: str = "public"

    @property
    def enabled(self) -> bool:
        return bool(self.instance_url and self.access_token)


@dataclass(frozen=True)
class TwitterConfig:
    api_key: str = ""
    api_secret: str = ""
    access_token: str = ""
    access_token_secret: str = ""

    @property
    def enabled(self) -> bool:
        return bool(
            self.api_key
            and self.api_secret
            and self.access_token
            and self.access_token_secret
        )


@dataclass(frozen=True)
class AdapterConfig:
    console: bool = True
    webhook: WebhookConfig = field(default_factory=WebhookConfig)
    telegram: TelegramConfig = field(default_factory=TelegramConfig)
    matrix: MatrixConfig = field(default_factory=MatrixConfig)
    nostr: NostrConfig = field(default_factory=NostrConfig)
    mastodon: MastodonConfig = field(default_factory=MastodonConfig)
    twitter: TwitterConfig = field(default_factory=TwitterConfig)

    def enabled_names(self) -> tuple[str, ...]:
        names: list[str] = []
        if self.console:
            names.append("console")
        if self.webhook.enabled:
            names.append("webhook")
        if self.telegram.enabled:
            names.append("telegram")
        if self.matrix.enabled:
            names.append("matrix")
        if self.nostr.enabled:
            names.append("nostr")
        if self.mastodon.enabled:
            names.append("mastodon")
        if self.twitter.enabled:
            names.append("twitter")
        return tuple(names)


@dataclass(frozen=True)
class Config:
    database_path: str = "/data/freeze-bot.sqlite3"
    poll_interval: float = 60.0
    health_host: str = "0.0.0.0"
    health_port: int = 8080
    health_stale_seconds: float = 300.0
    dry_run: bool = False
    log_level: str = "INFO"
    rpc_rate_limit: float = 5.0
    notify_rate_limit: float = 10.0
    retry_base_seconds: float = 2.0
    retry_cap_seconds: float = 300.0
    max_delivery_attempts: int = 12
    evm: EvmConfig = field(default_factory=EvmConfig)
    tron: TronConfig = field(default_factory=TronConfig)
    solana: SolanaConfig = field(default_factory=SolanaConfig)
    adapters: AdapterConfig = field(default_factory=AdapterConfig)

    @property
    def secrets(self) -> tuple[str, ...]:
        return tuple(
            item
            for item in (
                self.tron.api_key,
                self.adapters.webhook.secret,
                self.adapters.telegram.token,
                self.adapters.matrix.access_token,
                self.adapters.nostr.private_key,
                self.adapters.mastodon.access_token,
                self.adapters.twitter.api_secret,
                self.adapters.twitter.access_token_secret,
                self.adapters.twitter.access_token,
                self.adapters.twitter.api_key,
            )
            if item
        )

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> "Config":
        env = os.environ if env is None else env
        chains_raw = env.get("CHAINS")
        if chains_raw is None:
            chains_raw = "ethereum,tron,solana"
        chains = set(_csv(chains_raw.lower()))
        unknown = chains - {"ethereum", "tron", "solana"}
        if unknown:
            raise ConfigError(f"unknown CHAINS entries: {sorted(unknown)}")

        evm = EvmConfig(
            enabled="ethereum" in chains,
            chain_name="ethereum",
            chain_id=_int(env, "ETHEREUM_CHAIN_ID", 1, 1),
            rpc_url=_text(env, "ETHEREUM_RPC_URL", EvmConfig.rpc_url),
            confirmations=_int(env, "ETHEREUM_CONFIRMATIONS", 12, 0),
            block_range=_int(env, "ETHEREUM_BLOCK_RANGE", 2_000, 1),
            initial_lookback_blocks=_int(env, "ETHEREUM_INITIAL_LOOKBACK_BLOCKS", 50, 0),
            max_chunks_per_poll=_int(env, "ETHEREUM_MAX_CHUNKS_PER_POLL", 10, 1),
            start_block=(
                _int(env, "ETHEREUM_START_BLOCK", 0, 0)
                if _text(env, "ETHEREUM_START_BLOCK")
                else None
            ),
        )
        tron = TronConfig(
            enabled="tron" in chains,
            api_url=_text(env, "TRON_API_URL", TronConfig.api_url),
            api_key=_text(env, "TRON_API_KEY"),
            usdt_contract=_text(env, "TRON_USDT_CONTRACT", TronConfig.usdt_contract),
            lookback_seconds=_int(env, "TRON_INITIAL_LOOKBACK_SECONDS", 3_600, 0),
            page_limit=_int(env, "TRON_PAGE_LIMIT", 200, 1),
            max_pages_per_poll=_int(env, "TRON_MAX_PAGES_PER_POLL", 10, 1),
        )
        solana_programs = _csv(
            _text(
                env,
                "SOLANA_PROGRAMS",
                ",".join(SolanaConfig.programs),
            )
        )
        solana = SolanaConfig(
            enabled="solana" in chains,
            rpc_url=_text(env, "SOLANA_RPC_URL", SolanaConfig.rpc_url),
            programs=solana_programs,
            signature_limit=_int(env, "SOLANA_SIGNATURE_LIMIT", 250, 1),
            max_pages_per_poll=_int(env, "SOLANA_MAX_PAGES_PER_POLL", 10, 1),
            initial_transactions=_int(env, "SOLANA_INITIAL_TRANSACTIONS", 25, 0),
        )

        webhook = WebhookConfig(
            url=_text(env, "WEBHOOK_URL"), secret=_text(env, "WEBHOOK_SECRET")
        )
        telegram = TelegramConfig(
            token=_text(env, "TELEGRAM_BOT_TOKEN"),
            chat_id=_text(env, "TELEGRAM_CHAT_ID"),
            api_base=_text(env, "TELEGRAM_API_BASE", TelegramConfig.api_base).rstrip("/"),
        )
        matrix = MatrixConfig(
            homeserver=_text(env, "MATRIX_HOMESERVER").rstrip("/"),
            access_token=_text(env, "MATRIX_ACCESS_TOKEN"),
            room_id=_text(env, "MATRIX_ROOM_ID"),
        )
        nostr = NostrConfig(
            private_key=_text(env, "NOSTR_PRIVATE_KEY"),
            relays=_csv(_text(env, "NOSTR_RELAYS")),
            timeout=_float(env, "NOSTR_TIMEOUT", 10.0, 1.0),
        )
        mastodon = MastodonConfig(
            instance_url=_text(env, "MASTODON_INSTANCE_URL").rstrip("/"),
            access_token=_text(env, "MASTODON_ACCESS_TOKEN"),
            visibility=_text(env, "MASTODON_VISIBILITY", "public").lower(),
        )
        twitter = TwitterConfig(
            api_key=_text(env, "TWITTER_API_KEY"),
            api_secret=_text(env, "TWITTER_API_SECRET"),
            access_token=_text(env, "TWITTER_ACCESS_TOKEN"),
            access_token_secret=_text(env, "TWITTER_ACCESS_TOKEN_SECRET"),
        )
        adapters = AdapterConfig(
            console=_bool(env, "CONSOLE_NOTIFY", True),
            webhook=webhook,
            telegram=telegram,
            matrix=matrix,
            nostr=nostr,
            mastodon=mastodon,
            twitter=twitter,
        )

        config = cls(
            database_path=_text(env, "DATABASE_PATH", Config.database_path),
            poll_interval=_float(env, "POLL_INTERVAL", 60.0, 1.0),
            health_host=_text(env, "HEALTH_HOST", "0.0.0.0"),
            health_port=_int(env, "HEALTH_PORT", 8080, 1),
            health_stale_seconds=_float(
                env, "HEALTH_STALE_SECONDS", 300.0, 10.0
            ),
            dry_run=_bool(env, "DRY_RUN", False),
            log_level=_text(env, "LOG_LEVEL", "INFO").upper(),
            rpc_rate_limit=_float(env, "RPC_RATE_LIMIT", 5.0, 0.01),
            notify_rate_limit=_float(env, "NOTIFY_RATE_LIMIT", 10.0, 0.01),
            retry_base_seconds=_float(env, "RETRY_BASE_SECONDS", 2.0, 0.01),
            retry_cap_seconds=_float(env, "RETRY_CAP_SECONDS", 300.0, 1.0),
            max_delivery_attempts=_int(env, "MAX_DELIVERY_ATTEMPTS", 12, 0),
            evm=evm,
            tron=tron,
            solana=solana,
            adapters=adapters,
        )
        config.validate()
        return config

    def validate(self) -> None:
        if not self.database_path:
            raise ConfigError("DATABASE_PATH must not be empty")
        if not any((self.evm.enabled, self.tron.enabled, self.solana.enabled)):
            raise ConfigError("at least one chain must be enabled")
        if self.evm.enabled and not self.evm.rpc_url:
            raise ConfigError("ETHEREUM_RPC_URL is required when Ethereum is enabled")
        if self.tron.enabled and not self.tron.api_url:
            raise ConfigError("TRON_API_URL is required when Tron is enabled")
        if self.solana.enabled and not self.solana.rpc_url:
            raise ConfigError("SOLANA_RPC_URL is required when Solana is enabled")
        if not self.solana.programs:
            raise ConfigError("SOLANA_PROGRAMS must include at least one program")
        if self.solana.signature_limit > 1000:
            raise ConfigError("SOLANA_SIGNATURE_LIMIT must be <= 1000")
        if self.tron.page_limit > 200:
            raise ConfigError("TRON_PAGE_LIMIT must be <= 200")

        telegram = self.adapters.telegram
        if bool(telegram.token) != bool(telegram.chat_id):
            raise ConfigError("TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID must be set together")
        matrix = self.adapters.matrix
        if matrix.enabled and not (matrix.homeserver and matrix.room_id):
            raise ConfigError("MATRIX_HOMESERVER, MATRIX_ACCESS_TOKEN and MATRIX_ROOM_ID are required together")
        if any((matrix.homeserver, matrix.access_token, matrix.room_id)) and not matrix.enabled:
            raise ConfigError("MATRIX_HOMESERVER, MATRIX_ACCESS_TOKEN and MATRIX_ROOM_ID are required together")
        nostr = self.adapters.nostr
        if any((nostr.private_key, nostr.relays)) and not nostr.enabled:
            raise ConfigError("NOSTR_PRIVATE_KEY and NOSTR_RELAYS must be set together")
        mastodon = self.adapters.mastodon
        if any((mastodon.instance_url, mastodon.access_token)) and not mastodon.enabled:
            raise ConfigError(
                "MASTODON_INSTANCE_URL and MASTODON_ACCESS_TOKEN must be set together"
            )
        if mastodon.visibility not in ("public", "unlisted", "private", "direct"):
            raise ConfigError(
                "MASTODON_VISIBILITY must be public, unlisted, private or direct"
            )
        if mastodon.instance_url and not mastodon.instance_url.startswith(
            ("http://", "https://")
        ):
            raise ConfigError("MASTODON_INSTANCE_URL must be an http(s) URL")
        twitter = self.adapters.twitter
        twitter_values = (
            twitter.api_key,
            twitter.api_secret,
            twitter.access_token,
            twitter.access_token_secret,
        )
        if any(twitter_values) and not all(twitter_values):
            raise ConfigError("all four TWITTER_* credentials must be set together")
        if self.adapters.webhook.url and not self.adapters.webhook.url.startswith(
            ("http://", "https://")
        ):
            raise ConfigError("WEBHOOK_URL must be an http(s) URL")

        if not self.adapters.enabled_names() and not self.dry_run:
            raise ConfigError(
                "no notification adapter enabled; set WEBHOOK_URL, TELEGRAM_*, "
                "MATRIX_*, NOSTR_*, MASTODON_*, TWITTER_* or CONSOLE_NOTIFY=true"
            )

    def without_dry_run(self) -> "Config":
        return replace(self, dry_run=False)

    def summary(self) -> dict[str, Any]:
        return {
            "database_path": self.database_path,
            "poll_interval": self.poll_interval,
            "dry_run": self.dry_run,
            "chains": {
                "ethereum": {
                    "enabled": self.evm.enabled,
                    "rpc_configured": bool(self.evm.rpc_url),
                    "confirmations": self.evm.confirmations,
                },
                "tron": {
                    "enabled": self.tron.enabled,
                    "api_configured": bool(self.tron.api_url),
                    "api_key_configured": bool(self.tron.api_key),
                },
                "solana": {
                    "enabled": self.solana.enabled,
                    "rpc_configured": bool(self.solana.rpc_url),
                    "programs": len(self.solana.programs),
                },
            },
            "adapters": list(self.adapters.enabled_names()),
            "health": f"{self.health_host}:{self.health_port}",
        }
