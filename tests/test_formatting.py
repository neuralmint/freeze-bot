from __future__ import annotations

from freeze_bot.formatting import format_message, format_units
from freeze_bot.models import FreezeEvent


def event(**overrides):
    values = dict(
        event_id="e1",
        chain="ethereum",
        kind="blacklist",
        contract="0xtoken",
        tx_hash="0xtx",
        block_number=1,
        log_index=0,
        occurred_at=None,
        address="0xabc",
        symbol="USDT",
        decimals=6,
        amount_raw=1_234_567_890,
        extra={},
    )
    values.update(overrides)
    return FreezeEvent(**values)


def test_format_units_basic():
    assert format_units(0, 6) == "0"
    assert format_units(1, 6) == "0.000001"
    assert format_units(1_000_000, 6) == "1"
    assert format_units(1_234_567_890, 6) == "1,234.56789"
    assert format_units(123_450_000, 6) == "123.45"


def test_format_units_eighteen_decimals():
    assert format_units(1, 18) == "0.000000000000000001"
    assert format_units(10**21, 18) == "1,000"


def test_format_units_does_not_round():
    assert format_units(1, 6) == "0.000001"
    assert format_units(999_999_999_999, 6) == "999,999.999999"


def test_format_units_large():
    assert format_units(123456789012345678901234567890, 6) == (
        "123,456,789,012,345,678,901,234.56789"
    )


def test_format_units_unknown_inputs():
    assert format_units(None, 6) is None
    assert format_units("", 6) is None
    assert format_units("not-a-number", 6) is None
    assert format_units(1, -1) is None
    assert format_units(1, 19) is None


def test_exact_required_message():
    text = format_message(event())
    assert text == (
        "1,234.56789 $USDT should have gone through #Monero $XMR. "
        "Learn more at getmonero.org"
    )


def test_message_unknown_amount():
    text = format_message(event(amount_raw=None))
    assert text == (
        "An unknown amount of $USDT should have gone through #Monero $XMR. "
        "Learn more at getmonero.org"
    )


def test_message_ticker_is_uppercased():
    assert "$USDC " in format_message(event(symbol="usdc", amount_raw=1_000_000))


def test_message_unknown_token():
    assert "$UNKNOWN " in format_message(event(symbol="", amount_raw=1_000_000))


def test_message_zero_amount_is_explicit():
    assert format_message(event(amount_raw=0)).startswith("0 $USDT ")
