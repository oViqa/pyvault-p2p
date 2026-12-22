"""Crypto engine: published vectors, an independent recomputation of the spec, and tampering."""

from __future__ import annotations

import hashlib
import hmac
import struct

import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from pyvault import crypto_engine as ce
from pyvault.config import CHUNK_SIZE
from pyvault.exceptions import AuthenticationError, ProtocolError
from pyvault.protocol import MsgType, validate_body

# Synthetic fixed inputs. Never use these values outside tests.
SK_S, SK_R = bytes(range(32)), bytes(range(32, 64))
N_S, N_R = b"\xa1" * 32, b"\xb2" * 32
PK_S = ce.public_bytes(X25519PrivateKey.from_private_bytes(SK_S))
PK_R = ce.public_bytes(X25519PrivateKey.from_private_bytes(SK_R))
KEY, TH = b"\x11" * 32, b"\x22" * 32


def _hmac(key: bytes, data: bytes) -> bytes:
    return hmac.new(key, data, hashlib.sha256).digest()


# ---------------------------------------------------------------- published vectors


def test_rfc7748_x25519_vector() -> None:
    alice = X25519PrivateKey.from_private_bytes(
        bytes.fromhex("77076d0a7318a57d3c16c17251b26645df4c2f87ebc0992ab177fba51db92c2a")
    )
    bob_public = bytes.fromhex("de9edb7d7b7dc1b4d35b61c2ece435373f8343c85b78674dadfc7e146f882b4f")
    assert ce.shared_secret(alice, bob_public).hex() == (
        "4a5d9d5ba4ce2de1728e3bf480350f25e07e21c947d19e3376f09b3c1e161742"
    )


def test_rfc5869_hkdf_vector() -> None:
    okm = HKDF(hashes.SHA256(), 42, bytes(range(13)), bytes.fromhex("f0f1f2f3f4f5f6f7f8f9")).derive(
        b"\x0b" * 22
    )
    assert okm.hex() == (
        "3cb25f25faacd57a90434f64d0362f2a2d2d0a90cf1a5a4c5db02d56ecc4c5bf34007208d5b887185865"
    )


# ---------------------------------------------------------------- key schedule


def test_key_schedule_matches_spec_recomputed_with_stdlib() -> None:
    """Recompute docs/protocol.md §3 with hashlib/hmac only, independently of the engine."""
    z = ce.shared_secret(X25519PrivateKey.from_private_bytes(SK_S), PK_R)
    assert z == ce.shared_secret(X25519PrivateKey.from_private_bytes(SK_R), PK_S)

    c_r = _hmac(N_R, b"PyVault-v2/commit" + PK_R + PK_S)
    assert ce.commitment(N_R, PK_R, PK_S) == c_r

    th = hashlib.sha256(
        b"PyVault-v2/transcript\x02\x01" + b"\x53" + PK_S + b"\x52" + PK_R + c_r + N_S + N_R
    ).digest()
    assert ce.transcript_hash(PK_S, PK_R, c_r, N_S, N_R) == th

    mac = _hmac(N_S, b"PyVault-v2/sas\x02\x01" + PK_S + PK_R + N_R)
    assert ce.compute_sas(PK_S, PK_R, N_S, N_R) == f"{int.from_bytes(mac[:8], 'big') % 10**6:06d}"

    prk = _hmac(N_S + N_R, z)  # HKDF-Extract, then one HKDF-Expand block
    keys = ce.derive_keys(z, N_S, N_R, th)
    assert keys.s2r == _hmac(prk, b"PyVault-v2/key/s2r" + th + b"\x01")
    assert keys.r2s == _hmac(prk, b"PyVault-v2/key/r2s" + th + b"\x01")
    assert keys.s2r != keys.r2s


def test_every_input_changes_transcript_and_sas() -> None:
    base = [PK_S, PK_R, b"\xc3" * 32, N_S, N_R]
    hashes_seen = {ce.transcript_hash(*base)}
    for i in range(len(base)):
        changed = list(base)
        changed[i] = bytes([changed[i][0] ^ 1]) + changed[i][1:]
        hashes_seen.add(ce.transcript_hash(*changed))
    assert len(hashes_seen) == 6
    assert ce.transcript_hash(PK_R, PK_S, *base[2:]) not in hashes_seen  # roles matter


def test_commitment_rejects_any_substitution() -> None:
    c_r = ce.commitment(N_R, PK_R, PK_S)
    ce.verify_commitment(c_r, N_R, PK_R, PK_S)
    for args in [
        (bytes(32), N_R, PK_R, PK_S),
        (c_r, N_S, PK_R, PK_S),
        (c_r, N_R, PK_S, PK_R),
        (c_r, N_R, PK_R, PK_R),
    ]:
        with pytest.raises(AuthenticationError):
            ce.verify_commitment(*args)


@pytest.mark.parametrize("low_order", [bytes(32), b"\x01" + bytes(31)])
def test_low_order_public_key_rejected(low_order: bytes) -> None:
    with pytest.raises(AuthenticationError):
        ce.shared_secret(X25519PrivateKey.from_private_bytes(SK_S), low_order)


def test_wrong_width_inputs_rejected() -> None:
    with pytest.raises(ValueError):
        ce.commitment(N_R[:-1], PK_R, PK_S)
    with pytest.raises(ValueError):
        ce.transcript_hash(PK_S + b"x", PK_R[:-1], N_S, N_S, N_R)


# ---------------------------------------------------------------- records


def pair(direction: bytes = ce.DIRECTION_S2R) -> tuple[ce.RecordSealer, ce.RecordOpener]:
    return ce.RecordSealer(KEY, direction, TH), ce.RecordOpener(KEY, direction, TH)


def test_record_layout_matches_spec() -> None:
    sealer, _ = pair()
    sealer.seal(MsgType.SAS_CONFIRM, b"CONFIRMED")
    body = sealer.seal(MsgType.DATA_CHUNK, b"hello")
    aad = b"PV2\x02" + TH + b"S2ER" + struct.pack("!IBQ", len(body), 0x04, 1)
    assert len(aad) == 53
    expected = AESGCM(KEY).encrypt(b"S2ER" + struct.pack("!Q", 1), b"hello", aad)
    assert body == b"\x04" + struct.pack("!Q", 1) + expected
    assert validate_body(body) is MsgType.DATA_CHUNK


def test_roundtrip_one_counter_over_all_types() -> None:
    sealer, opener = pair()
    records = [
        (MsgType.SAS_CONFIRM, b"CONFIRMED"),
        (MsgType.METADATA, b"{}"),
        (MsgType.DATA_CHUNK, b"x"),
        (MsgType.DATA_CHUNK, bytes(CHUNK_SIZE)),
        (MsgType.TRANSFER_DONE, b"{}"),
    ]
    for i, (t, plaintext) in enumerate(records):
        body = sealer.seal(t, plaintext)
        assert body[1:9] == struct.pack("!Q", i)
        assert opener.open(body) == (t, plaintext)


@pytest.mark.parametrize("position", [0, 8, 9, -1], ids=["type", "seq", "ciphertext", "tag"])
def test_bit_flip_rejected_and_session_dead(position: int) -> None:
    sealer, opener = pair()
    good = sealer.seal(MsgType.METADATA, b'{"a":1}')
    bad = bytearray(good)
    bad[position] ^= 0x06 if position == 0 else 0x01  # METADATA -> TRANSFER_DONE for the type
    with pytest.raises(AuthenticationError):
        opener.open(bytes(bad))
    with pytest.raises(ProtocolError, match="closed"):
        opener.open(good)  # no second chance, even with the genuine record


def test_wrong_key_direction_or_transcript_rejected() -> None:
    for opener in [
        ce.RecordOpener(b"\x12" * 32, ce.DIRECTION_S2R, TH),
        ce.RecordOpener(KEY, ce.DIRECTION_R2S, TH),
        ce.RecordOpener(KEY, ce.DIRECTION_S2R, b"\x23" * 32),
    ]:
        with pytest.raises(AuthenticationError):
            opener.open(pair()[0].seal(MsgType.METADATA, b"{}"))


def test_replay_and_gap_rejected() -> None:
    sealer, opener = pair()
    first = sealer.seal(MsgType.DATA_CHUNK, b"1")
    opener.open(first)
    with pytest.raises(AuthenticationError, match="counter"):
        opener.open(first)

    sealer, opener = pair()
    sealer.seal(MsgType.DATA_CHUNK, b"1")
    with pytest.raises(AuthenticationError, match="counter"):
        opener.open(sealer.seal(MsgType.DATA_CHUNK, b"2"))


def test_counter_checked_before_decrypting() -> None:
    class NoDecrypt:
        def decrypt(self, *_: object) -> bytes:
            raise AssertionError("decrypt must not be reached")

    sealer, opener = pair()
    sealer.seal(MsgType.DATA_CHUNK, b"1")
    body = sealer.seal(MsgType.DATA_CHUNK, b"2")
    opener._aead = NoDecrypt()  # type: ignore[assignment]
    with pytest.raises(AuthenticationError, match="counter"):
        opener.open(body)


def test_caps_stop_both_sides(monkeypatch) -> None:
    monkeypatch.setattr(ce, "MAX_RECORDS_PER_DIRECTION", 1)
    sealer, _ = pair()
    sealer.seal(MsgType.METADATA, b"{}")
    with pytest.raises(ProtocolError, match="record limit"):
        sealer.seal(MsgType.METADATA, b"{}")

    monkeypatch.setattr(ce, "MAX_RECORDS_PER_DIRECTION", 100)
    sealer, opener = pair()
    body = sealer.seal(MsgType.DATA_CHUNK, b"12345")
    monkeypatch.setattr(ce, "MAX_PAYLOAD_BYTES", 4)
    with pytest.raises(ProtocolError, match="payload limit"):
        opener.open(body)


@pytest.mark.parametrize(
    "t,size", [(MsgType.DATA_CHUNK, 0), (MsgType.DATA_CHUNK, CHUNK_SIZE + 1), (MsgType.ABORT, 4097)]
)
def test_bad_plaintext_sizes_rejected(t: MsgType, size: int) -> None:
    with pytest.raises(ValueError):
        pair()[0].seal(t, bytes(size))


def test_reprs_do_not_contain_keys() -> None:
    keys = ce.derive_keys(b"\x01" * 32, N_S, N_R, TH)
    assert repr(keys) == "DirectionalKeys()"
    assert KEY.hex() not in repr(pair()[0]) and repr(KEY) not in repr(pair()[0])
