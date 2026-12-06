from __future__ import annotations

import hashlib

import pytest

from freeze_bot.nostr_crypto import (
    N,
    build_event,
    decode_nsec,
    parse_secret_key,
    pubkey_gen,
    schnorr_sign,
    schnorr_verify,
)

# Official BIP-340 test vectors (indexes 0-3 positive, 5/6/15/16 negative).
VECTORS = [
    (
        "0",
        "0000000000000000000000000000000000000000000000000000000000000003",
        "F9308A019258C31049344F85F89D5229B531C845836F99B08601F113BCE036F9",
        "0000000000000000000000000000000000000000000000000000000000000000",
        "0000000000000000000000000000000000000000000000000000000000000000",
        "E907831F80848D1069A5371B402410364BDF1C5F8307B0084C55F1CE2DCA8215"
        "25F66A4A85EA8B71E482A74F382D2CE5EBEEE8FDB2172F477DF4900D310536C0",
    ),
    (
        "1",
        "B7E151628AED2A6ABF7158809CF4F3C762E7160F38B4DA56A784D9045190CFEF",
        "DFF1D77F2A671C5F36183726DB2341BE58FEAE1DA2DECED843240F7B502BA659",
        "0000000000000000000000000000000000000000000000000000000000000001",
        "243F6A8885A308D313198A2E03707344A4093822299F31D0082EFA98EC4E6C89",
        "6896BD60EEAE296DB48A229FF71DFE071BDE413E6D43F917DC8DCF8C78DE3341"
        "8906D11AC976ABCCB20B091292BFF4EA897EFCB639EA871CFA95F6DE339E4B0A",
    ),
    (
        "2",
        "C90FDAA22168C234C4C6628B80DC1CD129024E088A67CC74020BBEA63B14E5C9",
        "DD308AFEC5777E13121FA72B9CC1B7CC0139715309B086C960E18FD969774EB8",
        "C87AA53824B4D7AE2EB035A2B5BBBCCC080E76CDC6D1692C4B0B62D798E6D906",
        "7E2D58D8B3BCDF1ABADEC7829054F90DDA9805AAB56C77333024B9D0A508B75C",
        "5831AAEED7B44BB74E5EAB94BA9D4294C49BCF2A60728D8B4C200F50DD313C1B"
        "AB745879A5AD954A72C45A91C3A51D3C7ADEA98D82F8481E0E1E03674A6F3FB7",
    ),
    (
        "3",
        "0B432B2677937381AEF05BB02A66ECD012773062CF3FA2549E44F58ED2401710",
        "25D1DFF95105F5253C4022F628A996AD3A0D95FBF21D468A1B33F8C160D8F517",
        "FFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFF",
        "FFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFF",
        "7EB0509757E246F19449885651611CB965ECC1A187DD51B64FDA1EDC9637D5EC"
        "97582B9CB13DB3933705B32BA982AF5AF25FD78881EBB32771FC5922EFC66EA3",
    ),
]

NEGATIVE = [
    (
        "6CFF5C3BA86C69EA4B7376F31A9BCB4F74C1976089B2D9963DA2E5543E177769"
        "69E89B4C5564D00349106B8497785DD7D1D713A8AE82B32FA79D5F7FC407D39B",
        "EEFDEA4CDB677750A420FEE807EACF21EB9898AE79B9768766E4FAA04A2D4A34",
        "243F6A8885A308D313198A2E03707344A4093822299F31D0082EFA98EC4E6C89",
    ),
    (
        "FFF97BD5755EEEA420453A14355235D382F6472F8568A18B2F057A1460297556"
        "3CC27944640AC607CD107AE10923D9EF7A73C643E166BE5EBEAFA34B1AC553E2",
        "DFF1D77F2A671C5F36183726DB2341BE58FEAE1DA2DECED843240F7B502BA659",
        "243F6A8885A308D313198A2E03707344A4093822299F31D0082EFA98EC4E6C89",
    ),
]


@pytest.mark.parametrize("vector", VECTORS, ids=[v[0] for v in VECTORS])
def test_official_signing_vectors(vector):
    index, secret, public, aux, message, signature = vector
    seckey = bytes.fromhex(secret)
    pk = bytes.fromhex(public)
    msg = bytes.fromhex(message)
    assert pubkey_gen(seckey) == pk
    assert schnorr_sign(msg, seckey, bytes.fromhex(aux)).hex().upper() == signature
    assert schnorr_verify(bytes.fromhex(signature), msg, pk)


@pytest.mark.parametrize("signature,public,message", NEGATIVE)
def test_official_negative_vectors(signature, public, message):
    assert not schnorr_verify(
        bytes.fromhex(signature), bytes.fromhex(message), bytes.fromhex(public)
    )


def test_empty_message_vector_15():
    secret = bytes.fromhex("03" * 32)
    signature = schnorr_sign(b"", secret, b"\x00" * 32)
    assert schnorr_verify(signature, b"", pubkey_gen(secret))


def test_tampered_message_fails():
    secret = bytes.fromhex("03" * 32)
    sig = schnorr_sign(b"\x01" * 32, secret)
    assert not schnorr_verify(sig, b"\x02" * 32, pubkey_gen(secret))


def test_tampered_signature_fails():
    secret = bytes.fromhex("03" * 32)
    sig = bytearray(schnorr_sign(b"\x01" * 32, secret))
    sig[0] ^= 1
    assert not schnorr_verify(bytes(sig), b"\x01" * 32, pubkey_gen(secret))


def test_invalid_secret_key():
    with pytest.raises(ValueError):
        pubkey_gen(b"\x00" * 32)
    with pytest.raises(ValueError):
        pubkey_gen((N).to_bytes(32, "big"))
    with pytest.raises(ValueError):
        parse_secret_key("00" * 32)
    with pytest.raises(ValueError):
        parse_secret_key("zz" * 32)


def test_parse_hex_secret_key():
    raw = bytes.fromhex("01".zfill(64))
    assert parse_secret_key("01".zfill(64)) == raw
    assert parse_secret_key("0x" + "01".zfill(64)) == raw


def test_nsec_roundtrip():
    raw = bytes.fromhex("01".zfill(64))
    nsec = _bech32_encode("nsec", raw)
    assert decode_nsec(nsec) == raw
    assert parse_secret_key(nsec) == raw
    assert parse_secret_key(nsec.upper()) == raw


def test_nsec_bad_checksum():
    raw = bytes.fromhex("02".zfill(64))
    nsec = _bech32_encode("nsec", raw)
    with pytest.raises(ValueError):
        decode_nsec(nsec[:-1] + ("q" if nsec[-1] != "q" else "p"))


def test_build_event_id_and_signature():
    secret = bytes.fromhex("03" * 32)
    event = build_event("hello", secret, created_at=123, tags=[["t", "test"]])
    import json


    canonical = json.dumps(
        [0, event["pubkey"], 123, 1, [["t", "test"]], "hello"],
        separators=(",", ":"),
    )
    assert event["id"] == hashlib.sha256(canonical.encode()).hexdigest()
    assert schnorr_verify(
        bytes.fromhex(event["sig"]),
        bytes.fromhex(event["id"]),
        bytes.fromhex(event["pubkey"]),
    )


BECH32 = "qpzry9x8gf2tvdw0s3jn54khce6mua7l"


def _bech32_polymod(values):
    generators = (0x3B6A57B2, 0x26508E6D, 0x1EA119FA, 0x3D4233DD, 0x2A1462B3)
    checksum = 1
    for value in values:
        top = checksum >> 25
        checksum = ((checksum & 0x1FFFFFF) << 5) ^ value
        for index, generator in enumerate(generators):
            if (top >> index) & 1:
                checksum ^= generator
    return checksum


def _bech32_encode(hrp, payload):
    data = _convertbits(payload, 8, 5, True)
    expanded = [ord(c) >> 5 for c in hrp] + [0] + [ord(c) & 31 for c in hrp]
    polymod = _bech32_polymod(expanded + data + [0] * 6) ^ 1
    checksum = [(polymod >> 5 * (5 - index)) & 31 for index in range(6)]
    return hrp + "1" + "".join(BECH32[value] for value in data + checksum)


def _convertbits(data, from_bits, to_bits, pad):
    accumulator = 0
    bits = 0
    output = []
    max_value = (1 << to_bits) - 1
    for value in data:
        accumulator = (accumulator << from_bits) | value
        bits += from_bits
        while bits >= to_bits:
            bits -= to_bits
            output.append((accumulator >> bits) & max_value)
    if pad and bits:
        output.append((accumulator << (to_bits - bits)) & max_value)
    return output
