"""Canonical notification text and amount rendering.

Bounty text (recovered 2026-12-06, comment 6162 and post description):

    XXX (amount) $XXX (ticker) should have gone through #Monero $XMR.
    Learn more at getmonero.org

The spelling in the post body is "trough"/"Lean more"; those are obvious
typos.  The published text uses the corrected wording below, matching the
format proposed and accepted in the bounty discussion.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:  # pragma: no cover - import cycle only for type checkers
    from .models import FreezeEvent

MAX_DECIMALS = 18


def format_units(raw: int | str | None, decimals: int) -> str | None:
    """Render a base-unit integer as a human amount with thousands separators.

    Returns ``None`` when the raw amount or decimals are unavailable.  Trailing
    fractional zeros are removed, but no rounding is performed: displaying a
    smaller amount than was actually frozen would be misleading.  Integer
    string arithmetic is used instead of ``Decimal`` so values larger than the
    default 28-digit decimal context are never rounded.
    """

    if raw is None or raw == "":
        return None
    try:
        value = int(raw)
        decimals = int(decimals)
    except (ValueError, TypeError):
        return None
    if decimals < 0 or decimals > MAX_DECIMALS:
        return None
    negative = value < 0
    digits = str(abs(value))
    if decimals:
        padded = digits.zfill(decimals + 1)
        integer = padded[:-decimals]
        fraction = padded[-decimals:].rstrip("0")
    else:
        integer = digits
        fraction = ""
    integer = f"{int(integer):,}" if integer else "0"
    rendered = ("-" if negative else "") + integer
    if fraction:
        rendered += "." + fraction
    return rendered


def format_message(event: FreezeEvent) -> str:
    """Return the exact public notification text for an event."""

    amount = event.amount_display
    ticker = (event.symbol or "UNKNOWN").upper()
    if amount is None:
        return (
            f"An unknown amount of ${ticker} should have gone through "
            "#Monero $XMR. Learn more at getmonero.org"
        )
    return (
        f"{amount} ${ticker} should have gone through #Monero $XMR. "
        "Learn more at getmonero.org"
    )
