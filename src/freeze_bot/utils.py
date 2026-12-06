"""Small shared utilities: time, hex, base58 and redaction."""

from __future__ import annotations

import datetime as _dt
import hashlib
import re
from typing import Iterable

B58_ALPHABET = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"


def utc_iso(timestamp: float | int | None) -> str | None:
    if timestamp is None:
        return None
    return (
        _dt.datetime.fromtimestamp(float(timestamp), tz=_dt.timezone.utc)
        .replace(microsecond=0)
        .isoformat()
        .replace("+00:00", "Z")
    )


def iso_from_millis(value: int | float | str | None) -> str | None:
    if value in (None, ""):
        return None
    return utc_iso(int(value) / 1000)


def base58_encode(raw: bytes) -> str:
    number = int.from_bytes(raw, "big")
    encoded = ""
    while number:
        number, remainder = divmod(number, 58)
        encoded = B58_ALPHABET[remainder] + encoded
    pad = 0
    for byte in raw:
        if byte != 0:
            break
        pad += 1
    return "1" * pad + encoded


def base58check_encode(payload: bytes) -> str:
    checksum = hashlib.sha256(hashlib.sha256(payload).digest()).digest()[:4]
    return base58_encode(payload + checksum)


def tron_address_to_base58(value: str) -> str:
    """Normalise a Tron event address to its base58check form.

    TronGrid returns event addresses as 40 hex characters without the 0x41
    network prefix.  Some providers return 42-character hex with ``41`` or a
    ``0x`` prefix; base58 values pass through unchanged.
    """

    if not value:
        return value
    text = value.strip()
    if text.startswith("T") and len(text) >= 30:
        return text
    if text.lower().startswith("0x"):
        text = text[2:]
    if len(text) == 40:
        text = "41" + text
    if len(text) == 42 and text.lower().startswith("41"):
        try:
            return base58check_encode(bytes.fromhex(text))
        except ValueError:
            return value
    return value



def base58_decode(value: str) -> bytes:
    number = 0
    for char in value:
        index = B58_ALPHABET.find(char)
        if index < 0:
            raise ValueError("invalid base58 character")
        number = number * 58 + index
    raw = number.to_bytes((number.bit_length() + 7) // 8 or 0, "big")
    pad = 0
    for char in value:
        if char != "1":
            break
        pad += 1
    return b"\x00" * pad + raw


def base58check_decode(value: str) -> bytes:
    raw = base58_decode(value)
    if len(raw) < 5:
        raise ValueError("base58check value too short")
    payload, checksum = raw[:-4], raw[-4:]
    expected = hashlib.sha256(hashlib.sha256(payload).digest()).digest()[:4]
    if not hmac_compare(checksum, expected):
        raise ValueError("invalid base58check checksum")
    return payload


def hmac_compare(left: bytes, right: bytes) -> bool:
    import hmac

    return hmac.compare_digest(left, right)


def tron_address_to_hex(value: str) -> str:
    """Return the 20-byte hex payload (40 chars) for a Tron address."""

    text = value.strip()
    if text.startswith("T") and len(text) >= 30:
        payload = base58check_decode(text)
        if len(payload) != 21 or payload[0] != 0x41:
            raise ValueError("not a Tron base58check address")
        return payload[1:].hex()
    if text.lower().startswith("0x"):
        text = text[2:]
    if len(text) == 42 and text.lower().startswith("41"):
        return text[2:]
    if len(text) == 40:
        return text
    raise ValueError("invalid Tron hex address")


def redact(text: str, secrets: Iterable[str]) -> str:
    result = str(text)
    for secret in secrets:
        if secret:
            result = result.replace(secret, "[REDACTED]")
    return result


def short(value: str, length: int = 12) -> str:
    return value if len(value) <= length else value[:length] + "…"


def hex_to_int(value: str | int | None, default: int | None = None) -> int | None:
    if value is None or value == "":
        return default
    if isinstance(value, int):
        return value
    try:
        return int(value, 16) if value.startswith("0x") else int(value)
    except (TypeError, ValueError):
        return default


def strip_0x(value: str) -> str:
    return value[2:] if value.lower().startswith("0x") else value


def word_to_address(word: str) -> str:
    """Extract a 20-byte address from a 32-byte ABI word or topic."""

    clean = strip_0x(word)
    if len(clean) < 40:
        return ""
    return "0x" + clean[-40:].lower()


def is_hex(value: str) -> bool:
    return bool(re.fullmatch(r"(?:0x)?[0-9a-fA-F]*", value or ""))
