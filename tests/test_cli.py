from __future__ import annotations

import json
from dataclasses import replace

import pytest

from freeze_bot.cli import build_application, build_parser, main
from freeze_bot.config import Config
from freeze_bot.dispatcher import DrainResult
from freeze_bot.health import HealthState
from freeze_bot.service import LoopResult


def test_parser_defaults():
    args = build_parser().parse_args([])
    assert args.once is False
    assert args.dry_run is False


def test_check_config_output(monkeypatch, capsys):
    monkeypatch.setenv("CHAINS", "solana")
    monkeypatch.setenv("CONSOLE_NOTIFY", "true")
    monkeypatch.setenv("SOLANA_RPC_URL", "http://127.0.0.1:1")
    assert main(["--check-config"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["chains"]["solana"]["enabled"] is True
    assert payload["adapters"] == ["console"]


def test_invalid_config_returns_two(monkeypatch, capsys):
    monkeypatch.setenv("CHAINS", "bitcoin")
    assert main(["--check-config"]) == 2
    assert "unknown CHAINS" in capsys.readouterr().err


def test_build_application_smoke(tmp_path):
    config = Config.from_env(
        {
            "CHAINS": "solana",
            "CONSOLE_NOTIFY": "true",
            "SOLANA_RPC_URL": "http://127.0.0.1:1",
            "DATABASE_PATH": str(tmp_path / "app.sqlite3"),
        }
    )
    app = build_application(config)
    try:
        assert len(app.service.pollers) == 1
        assert app.service.pollers[0].name == "solana"
        assert app.store.event_count() == 0
    finally:
        app.close()


def test_retry_dead_command(monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("CHAINS", "solana")
    monkeypatch.setenv("CONSOLE_NOTIFY", "true")
    monkeypatch.setenv("SOLANA_RPC_URL", "http://127.0.0.1:1")
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "dead.sqlite3"))
    assert main(["--retry-dead"]) == 0
    assert "requeued 0" in capsys.readouterr().out


def test_once_uses_application(monkeypatch, tmp_path, capsys):
    config = replace(
        Config.from_env(
            {
                "CHAINS": "solana",
                "CONSOLE_NOTIFY": "true",
                "SOLANA_RPC_URL": "http://127.0.0.1:1",
                "DATABASE_PATH": str(tmp_path / "once.sqlite3"),
                "DRY_RUN": "true",
            }
        )
    )

    class FakeService:
        def run_once(self):
            return LoopResult(polls=1, events_found=0, errors=[], delivery=DrainResult())

    class FakeApp:
        def __init__(self):
            self.service = FakeService()
            from freeze_bot.state import StateStore

            self.store = StateStore(str(tmp_path / "fake.sqlite3"))
            self.health = HealthState(self.store)
            self.health.mark_loop()

        def close(self):
            self.store.close()

    monkeypatch.setattr("freeze_bot.cli._load_config", lambda args: config)
    monkeypatch.setattr("freeze_bot.cli.build_application", lambda cfg: FakeApp())
    assert main(["--once"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "ok"
    assert payload["loop"]["polls"] == 1


def test_version_exits_zero(capsys):
    with pytest.raises(SystemExit) as info:
        main(["--version"])
    assert info.value.code == 0
    assert "1.0.0" in capsys.readouterr().out


def test_build_application_with_all_chains(tmp_path):
    config = Config.from_env(
        {
            "CHAINS": "ethereum,tron,solana",
            "CONSOLE_NOTIFY": "true",
            "DATABASE_PATH": str(tmp_path / "all.sqlite3"),
            "ETHEREUM_RPC_URL": "http://127.0.0.1:1",
            "TRON_API_URL": "http://127.0.0.1:2",
            "SOLANA_RPC_URL": "http://127.0.0.1:3",
        }
    )
    app = build_application(config)
    try:
        assert {p.name for p in app.service.pollers} == {"evm:ethereum", "tron:usdt", "solana"}
    finally:
        app.close()


def test_startup_error_for_bad_nostr_key(monkeypatch, capsys, tmp_path):
    monkeypatch.setenv("CHAINS", "solana")
    monkeypatch.setenv("CONSOLE_NOTIFY", "true")
    monkeypatch.setenv("NOSTR_PRIVATE_KEY", "nsec1invalid")
    monkeypatch.setenv("NOSTR_RELAYS", "wss://relay")
    monkeypatch.setenv("SOLANA_RPC_URL", "http://127.0.0.1:1")
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "bad.sqlite3"))
    assert main(["--once"]) == 2
    assert "startup error" in capsys.readouterr().err


def test_check_config_lists_mastodon(monkeypatch, capsys):
    monkeypatch.setenv("CHAINS", "solana")
    monkeypatch.setenv("CONSOLE_NOTIFY", "false")
    monkeypatch.setenv("SOLANA_RPC_URL", "http://127.0.0.1:1")
    monkeypatch.setenv("MASTODON_INSTANCE_URL", "https://mastodon.test")
    monkeypatch.setenv("MASTODON_ACCESS_TOKEN", "token")
    assert main(["--check-config"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["adapters"] == ["mastodon"]
    assert "token" not in json.dumps(payload)
