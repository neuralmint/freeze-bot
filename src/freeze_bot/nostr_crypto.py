"""BIP-340 Schnorr signatures and NIP-01 event construction.

Implemented with the standard library so the Nostr adapter has no C
dependency.  Correctness is pinned by the official BIP-340 test vectors in
``tests/test_nostr_crypto.py``.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any, Sequence

P = 0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFEFFFFFC2F
N = 0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFEBAAEDCE6AF48A03BBFD25E8CD0364141
GX = 0x79BE667EF9DCBBAC55A06295CE870B07029BFCDB2DCE28D959F2815B16F81798
GY = 0x483ADA7726A3C4655DA4FBFC0E1108A8FD17B448A68554199C47D08FFB10D4B8
G = (GX, GY)

Point = tuple[int, int] | None


def _point_add(left: Point, right: Point) -> Point:
    if left is None:
        return right
    if right is None:
        return left
    x1, y1 = left
    x2, y2 = right
    if x1 == x2 and (y1 + y2) % P == 0:
        return None
    if left == right:
        slope = (3 * x1 * x1) * pow(2 * y1, -1, P) % P
    else:
        slope = (y2 - y1) * pow(x2 - x1, -1, P) % P
    x3 = (slope * slope - x1 - x2) % P
    y3 = (slope * (x1 - x3) - y1) % P
    return x3, y3


def _point_mul(scalar: int, point: Point = G) -> Point:
    result: Point = None
    addend = point
    while scalar:
        if scalar & 1:
            result = _point_add(result, addend)
        addend = _point_add(addend, addend)
        scalar >>= 1
    return result


def _lift_x(x: int) -> Point:
    if x >= P:
        return None
    c = (pow(x, 3, P) + 7) % P
    y = pow(c, (P + 1) // 4, P)
    if pow(y, 2, P) != c:
        return None
    return (x, y if y % 2 == 0 else P - y)


def tagged_hash(tag: str, message: bytes) -> bytes:
    tag_hash = hashlib.sha256(tag.encode()).digest()
    return hashlib.sha256(tag_hash + tag_hash + message).digest()


def _int(value: bytes) -> int:
    return int.from_bytes(value, "big")


def _bytes32(value: int) -> bytes:
    return value.to_bytes(32, "big")


def pubkey_gen(seckey: bytes) -> bytes:
    d0 = _int(seckey)
    if not 1 <= d0 <= N - 1:
        raise ValueError("secret key out of range")
    point = _point_mul(d0)
    assert point is not None
    return _bytes32(point[0])


def schnorr_sign(message: bytes, seckey: bytes, aux_rand: bytes | None = None) -> bytes:
    if len(seckey) != 32:
        raise ValueError("secret key must be 32 bytes")
    aux = b"\x00" * 32 if aux_rand is None else aux_rand
    if len(aux) != 32:
        raise ValueError("aux_rand must be 32 bytes")
    d0 = _int(seckey)
    if not 1 <= d0 <= N - 1:
        raise ValueError("secret key out of range")
    point = _point_mul(d0)
    assert point is not None
    d = d0 if point[1] % 2 == 0 else N - d0
    t = _bytes32(d ^ _int(tagged_hash("BIP0340/aux", aux)))
    rand = tagged_hash("BIP0340/nonce", t + _bytes32(point[0]) + message)
    k0 = _int(rand) % N
    if k0 == 0:
        raise ValueError("nonce generation failed")
    nonce_point = _point_mul(k0)
    assert nonce_point is not None
    k = k0 if nonce_point[1] % 2 == 0 else N - k0
    challenge = _int(
        tagged_hash(
            "BIP0340/challenge",
            _bytes32(nonce_point[0]) + _bytes32(point[0]) + message,
        )
    ) % N
    signature = _bytes32(nonce_point[0]) + _bytes32((k + challenge * d) % N)
    if not schnorr_verify(signature, message, _bytes32(point[0])):
        raise ValueError("signature self-verification failed")
    return signature


def schnorr_verify(signature: bytes, message: bytes, pubkey: bytes) -> bool:
    if len(signature) != 64 or len(pubkey) != 32:
        return False
    point = _lift_x(_int(pubkey))
    if point is None:
        return False
    r = _int(signature[:32])
    s = _int(signature[32:])
    if r >= P or s >= N:
        return False
    challenge = _int(
        tagged_hash("BIP0340/challenge", signature[:32] + pubkey + message)
    ) % N
    left = _point_mul(s)
    # R = s*G - e*P; BIP-340 requires R to have even Y and x(R) == r.
    right = _point_mul((N - challenge) % N, point)
    checked = _point_add(left, right)
    if checked is None:
        return False
    return checked[1] % 2 == 0 and checked[0] == r


BECH32_CHARSET = "qpzry9x8gf2tvdw0s3jn54khce6mua7l"


def _bech32_polymod(values: Sequence[int]) -> int:
    generators = (0x3B6A57B2, 0x26508E6D, 0x1EA119FA, 0x3D4233DD, 0x2A1462B3)
    checksum = 1
    for value in values:
        top = checksum >> 25
        checksum = ((checksum & 0x1FFFFFF) << 5) ^ value
        for index, generator in enumerate(generators):
            if (top >> index) & 1:
                checksum ^= generator
    return checksum


def _bech32_hrp_expand(hrp: str) -> list[int]:
    return [ord(char) >> 5 for char in hrp] + [0] + [ord(char) & 31 for char in hrp]


def _convertbits(data: Sequence[int], from_bits: int, to_bits: int, pad: bool) -> bytes:
    accumulator = 0
    bits = 0
    output = bytearray()
    max_value = (1 << to_bits) - 1
    for value in data:
        if value < 0 or value >> from_bits:
            raise ValueError("invalid bech32 data")
        accumulator = (accumulator << from_bits) | value
        bits += from_bits
        while bits >= to_bits:
            bits -= to_bits
            output.append((accumulator >> bits) & max_value)
    if pad:
        if bits:
            output.append((accumulator << (to_bits - bits)) & max_value)
    elif bits >= from_bits or ((accumulator << (to_bits - bits)) & max_value):
        raise ValueError("invalid bech32 padding")
    return bytes(output)


def decode_nsec(value: str) -> bytes:
    """Decode a NIP-19 ``nsec1…`` secret key."""

    text = value.strip().lower()
    if not text.startswith("nsec1"):
        raise ValueError("not an nsec key")
    position = text.rfind("1")
    hrp, payload = text[:position], text[position + 1 :]
    if hrp != "nsec" or len(payload) < 7:
        raise ValueError("invalid nsec prefix")
    data = [BECH32_CHARSET.find(char) for char in payload]
    if any(index < 0 for index in data):
        raise ValueError("invalid bech32 character")
    if _bech32_polymod(_bech32_hrp_expand(hrp) + data) != 1:
        raise ValueError("invalid bech32 checksum")
    decoded = _convertbits(data[:-6], 5, 8, False)
    if len(decoded) != 32:
        raise ValueError("nsec must decode to 32 bytes")
    return decoded


def parse_secret_key(value: str) -> bytes:
    text = value.strip()
    if text.lower().startswith("nsec1"):
        raw = decode_nsec(text.lower())
    else:
        text = text[2:] if text.lower().startswith("0x") else text
        try:
            raw = bytes.fromhex(text)
        except ValueError as exc:
            raise ValueError("NOSTR_PRIVATE_KEY must be 32-byte hex or nsec") from exc
    if len(raw) != 32:
        raise ValueError("NOSTR_PRIVATE_KEY must be 32 bytes")
    if not 1 <= _int(raw) <= N - 1:
        raise ValueError("NOSTR_PRIVATE_KEY is out of range")
    return raw


def build_event(
    content: str,
    secret_key: bytes,
    *,
    created_at: int,
    kind: int = 1,
    tags: Sequence[Sequence[str]] | None = None,
) -> dict[str, Any]:
    pubkey = pubkey_gen(secret_key).hex()
    event_tags = [list(tag) for tag in (tags or [])]
    serialized = json.dumps(
        [0, pubkey, int(created_at), int(kind), event_tags, content],
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode()
    event_id = hashlib.sha256(serialized).digest()
    signature = schnorr_sign(event_id, secret_key)
    return {
        "id": event_id.hex(),
        "pubkey": pubkey,
        "created_at": int(created_at),
        "kind": int(kind),
        "tags": event_tags,
        "content": content,
        "sig": signature.hex(),
    }
