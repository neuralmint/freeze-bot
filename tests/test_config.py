from __future__ import annotations

import pytest

from freeze_bot.config import Config
from freeze_bot.errors import ConfigError


def test_defaults_enable_all_chains_and_console():
    config = Config.from_env({})
    assert config.evm.enabled
    assert config.tron.enabled
    assert config.solana.enabled
    assert config.adapters.console
    assert config.adapters.enabled_names() == ("console",)
    assert config.evm.confirmations == 12
    assert config.tron.usdt_contract == "TR7NHqjeKQxGTCi8q8ZY4pL8otSzgjLj6t"


def test_chain_selection():
    config = Config.from_env({"CHAINS": "tron", "CONSOLE_NOTIFY": "true"})
    assert config.tron.enabled
    assert not config.evm.enabled
    assert not config.solana.enabled


def test_unknown_chain_rejected():
    with pytest.raises(ConfigError):
        Config.from_env({"CHAINS": "ethereum,bitcoin"})


def test_no_chain_rejected():
    with pytest.raises(ConfigError):
        Config.from_env({"CHAINS": ""})


def test_no_adapter_rejected():
    with pytest.raises(ConfigError):
        Config.from_env({"CONSOLE_NOTIFY": "false"})


def test_dry_run_allows_no_adapters():
    config = Config.from_env({"CONSOLE_NOTIFY": "false", "DRY_RUN": "true"})
    assert config.dry_run
    assert config.adapters.enabled_names() == ()


def test_telegram_requires_both_values():
    with pytest.raises(ConfigError):
        Config.from_env({"TELEGRAM_BOT_TOKEN": "token"})
    with pytest.raises(ConfigError):
        Config.from_env({"TELEGRAM_CHAT_ID": "chat"})


def test_telegram_valid():
    config = Config.from_env(
        {"CONSOLE_NOTIFY": "false", "TELEGRAM_BOT_TOKEN": "t", "TELEGRAM_CHAT_ID": "c"}
    )
    assert config.adapters.enabled_names() == ("telegram",)


def test_matrix_requires_all_values():
    with pytest.raises(ConfigError):
        Config.from_env({"MATRIX_HOMESERVER": "https://m"})


def test_matrix_valid():
    config = Config.from_env(
        {
            "CONSOLE_NOTIFY": "false",
            "MATRIX_HOMESERVER": "https://m/",
            "MATRIX_ACCESS_TOKEN": "t",
            "MATRIX_ROOM_ID": "!r:s",
        }
    )
    assert config.adapters.enabled_names() == ("matrix",)
    assert config.adapters.matrix.homeserver == "https://m"


def test_nostr_requires_key_and_relay():
    with pytest.raises(ConfigError):
        Config.from_env({"CONSOLE_NOTIFY": "false", "NOSTR_PRIVATE_KEY": "01" * 32})


def test_nostr_valid():
    config = Config.from_env(
        {
            "CONSOLE_NOTIFY": "false",
            "NOSTR_PRIVATE_KEY": "01" * 32,
            "NOSTR_RELAYS": "wss://one,wss://two",
        }
    )
    assert config.adapters.enabled_names() == ("nostr",)
    assert config.adapters.nostr.relays == ("wss://one", "wss://two")


def test_twitter_requires_all_four():
    with pytest.raises(ConfigError):
        Config.from_env({"CONSOLE_NOTIFY": "false", "TWITTER_API_KEY": "k"})


def test_twitter_valid():
    config = Config.from_env(
        {
            "CONSOLE_NOTIFY": "false",
            "TWITTER_API_KEY": "k",
            "TWITTER_API_SECRET": "s",
            "TWITTER_ACCESS_TOKEN": "a",
            "TWITTER_ACCESS_TOKEN_SECRET": "as",
        }
    )
    assert config.adapters.enabled_names() == ("twitter",)


def test_webhook_valid():
    config = Config.from_env(
        {"CONSOLE_NOTIFY": "false", "WEBHOOK_URL": "https://example.test/hook"}
    )
    assert config.adapters.enabled_names() == ("webhook",)


def test_webhook_invalid_url():
    with pytest.raises(ConfigError):
        Config.from_env(
            {"CONSOLE_NOTIFY": "false", "WEBHOOK_URL": "ftp://example.test/hook"}
        )


def test_boolean_parsing_error():
    with pytest.raises(ConfigError):
        Config.from_env({"CONSOLE_NOTIFY": "maybe"})


def test_integer_parsing_error():
    with pytest.raises(ConfigError):
        Config.from_env({"ETHEREUM_CONFIRMATIONS": "twelve"})


def test_negative_confirmation_rejected():
    with pytest.raises(ConfigError):
        Config.from_env({"ETHEREUM_CONFIRMATIONS": "-1"})


def test_start_block_optional():
    config = Config.from_env({"ETHEREUM_START_BLOCK": "123"})
    assert config.evm.start_block == 123
    assert Config.from_env({}).evm.start_block is None


def test_solana_limit_validation():
    with pytest.raises(ConfigError):
        Config.from_env({"SOLANA_SIGNATURE_LIMIT": "1001"})


def test_tron_page_limit_validation():
    with pytest.raises(ConfigError):
        Config.from_env({"TRON_PAGE_LIMIT": "201"})


def test_summary_never_contains_secrets():
    config = Config.from_env(
        {
            "CONSOLE_NOTIFY": "false",
            "TELEGRAM_BOT_TOKEN": "secret-token",
            "TELEGRAM_CHAT_ID": "123",
            "TRON_API_KEY": "tron-secret",
            "WEBHOOK_URL": "https://example.test/hook",
            "WEBHOOK_SECRET": "hook-secret",
        }
    )
    summary = str(config.summary())
    assert "secret-token" not in summary
    assert "tron-secret" not in summary
    assert "hook-secret" not in summary
    assert "telegram" in summary


def test_secrets_property():
    config = Config.from_env(
        {
            "CONSOLE_NOTIFY": "false",
            "TELEGRAM_BOT_TOKEN": "secret-token",
            "TELEGRAM_CHAT_ID": "123",
            "TRON_API_KEY": "tron-secret",
        }
    )
    assert "secret-token" in config.secrets
    assert "tron-secret" in config.secrets


def test_cli_style_overrides_validate():
    from dataclasses import replace

    config = replace(Config.from_env({}), dry_run=True)
    config.validate()
    assert config.dry_run


def test_dotenv_example_is_runnable():
    from pathlib import Path

    example = Path(__file__).resolve().parents[1] / ".env.example"
    env = {}
    for line in example.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        env[key] = value
    config = Config.from_env(env)
    assert config.adapters.console
    assert config.evm.enabled and config.tron.enabled and config.solana.enabled


def test_mastodon_requires_instance_and_token_together():
    with pytest.raises(ConfigError):
        Config.from_env({"MASTODON_INSTANCE_URL": "https://mastodon.test"})
    with pytest.raises(ConfigError):
        Config.from_env({"MASTODON_ACCESS_TOKEN": "token"})


def test_mastodon_valid():
    config = Config.from_env(
        {
            "CONSOLE_NOTIFY": "false",
            "MASTODON_INSTANCE_URL": "https://mastodon.test/",
            "MASTODON_ACCESS_TOKEN": "token",
            "MASTODON_VISIBILITY": "private",
        }
    )
    assert config.adapters.enabled_names() == ("mastodon",)
    assert config.adapters.mastodon.instance_url == "https://mastodon.test"
    assert config.adapters.mastodon.visibility == "private"


def test_mastodon_invalid_visibility():
    with pytest.raises(ConfigError):
        Config.from_env(
            {
                "MASTODON_INSTANCE_URL": "https://mastodon.test",
                "MASTODON_ACCESS_TOKEN": "token",
                "MASTODON_VISIBILITY": "secret",
            }
        )


def test_mastodon_invalid_instance_url():
    with pytest.raises(ConfigError):
        Config.from_env(
            {
                "MASTODON_INSTANCE_URL": "ftp://mastodon.test",
                "MASTODON_ACCESS_TOKEN": "token",
            }
        )


def test_mastodon_summary_hides_token():
    config = Config.from_env(
        {
            "CONSOLE_NOTIFY": "false",
            "MASTODON_INSTANCE_URL": "https://mastodon.test",
            "MASTODON_ACCESS_TOKEN": "mastodon-secret",
        }
    )
    summary = config.summary()
    assert "mastodon" in summary["adapters"]
    assert "mastodon-secret" not in str(summary)
    assert "mastodon-secret" in config.secrets
