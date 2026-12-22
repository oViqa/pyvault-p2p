"""Cryptographic building blocks of wire v2 (docs/protocol.md §3-4). No I/O, no protocol state.

Only standard primitives from ``cryptography`` are used: X25519, HMAC-SHA256, HKDF-SHA256,
SHA-256 and AES-256-GCM. The way they are combined follows docs/protocol.md; that adaptation
has no security proof (ADR-003).

Security invariants:
* Every hash, HMAC and HKDF input is a label followed by fixed-width fields, so two different
  inputs can never serialise to the same bytes.
* nonce = direction || seq. Each direction has its own key and one counter over every record,
  so a (key, nonce) pair is used at most once.
* The counter is checked before decrypting; nothing is returned before the tag is verified.
* Any failure destroys the cipher object: its key is dropped and it cannot be used again.
* No key, nonce value or SAS appears in an exception message or a repr.
"""

from __future__ import annotations

import hmac as _stdlib_hmac
import struct
from dataclasses import dataclass, field

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes, hmac
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from .config import (
    CHUNK_SIZE,
    MAX_CONTROL_PLAINTEXT,
    MAX_PAYLOAD_BYTES,
    MAX_RECORDS_PER_DIRECTION,
    PROTECTED_HEADER_SIZE,
    SUITE_X25519_HKDF_SHA256_AES256GCM,
    TAG_SIZE,
    WIRE_VERSION,
)
from .exceptions import AuthenticationError, ProtocolError
from .protocol import MsgType, Role, protected_header, split_protected

KEY_SIZE = 32
SAS_MODULUS = 10**6

_VER_SUITE = bytes([WIRE_VERSION, SUITE_X25519_HKDF_SHA256_AES256GCM])
_NONCE = struct.Struct("!4sQ")
_AAD = struct.Struct("!3sB32s4sIBQ")  # "PV2", version, TH, direction, body length, type, seq

DIRECTION_S2R = b"S2ER"
DIRECTION_R2S = b"R2ES"


def _fixed(*values: bytes) -> bytes:
    """Concatenate values that must all be exactly 32 bytes."""
    if any(len(v) != 32 for v in values):
        raise ValueError("expected 32-byte values")
    return b"".join(values)


def _hmac_sha256(key: bytes, data: bytes) -> bytes:
    h = hmac.HMAC(key, hashes.SHA256())
    h.update(data)
    return h.finalize()


# ---------------------------------------------------------------- key agreement


def public_bytes(private: X25519PrivateKey) -> bytes:
    return private.public_key().public_bytes_raw()


def shared_secret(private: X25519PrivateKey, peer_public: bytes) -> bytes:
    """X25519. ``cryptography`` raises ValueError for an all-zero result (low-order point)."""
    try:
        return private.exchange(X25519PublicKey.from_public_bytes(peer_public))
    except ValueError:
        raise AuthenticationError("invalid peer public key") from None


# ---------------------------------------------------------------- commitment, SAS, keys


def commitment(n_r: bytes, pk_r: bytes, pk_s: bytes) -> bytes:
    """C_R: binds the receiver to N_R and to both public keys before it learns N_S."""
    return _hmac_sha256(_fixed(n_r), b"PyVault-v2/commit" + _fixed(pk_r, pk_s))


def verify_commitment(c_r: bytes, n_r: bytes, pk_r: bytes, pk_s: bytes) -> None:
    if not _stdlib_hmac.compare_digest(c_r, commitment(n_r, pk_r, pk_s)):
        raise AuthenticationError("handshake commitment does not match")


def transcript_hash(pk_s: bytes, pk_r: bytes, c_r: bytes, n_s: bytes, n_r: bytes) -> bytes:
    h = hashes.Hash(hashes.SHA256())
    h.update(b"PyVault-v2/transcript" + _VER_SUITE)
    h.update(bytes([Role.SENDER]) + _fixed(pk_s))
    h.update(bytes([Role.RECEIVER]) + _fixed(pk_r))
    h.update(_fixed(c_r, n_s, n_r))
    return h.finalize()


def compute_sas(pk_s: bytes, pk_r: bytes, n_s: bytes, n_r: bytes) -> str:
    """Six digits for the users to compare, leading zeroes kept. Never used as a key."""
    mac = _hmac_sha256(_fixed(n_s), b"PyVault-v2/sas" + _VER_SUITE + _fixed(pk_s, pk_r, n_r))
    return f"{int.from_bytes(mac[:8], 'big') % SAS_MODULUS:06d}"


@dataclass(frozen=True)
class DirectionalKeys:
    s2r: bytes = field(repr=False)
    r2s: bytes = field(repr=False)


def derive_keys(z: bytes, n_s: bytes, n_r: bytes, th: bytes) -> DirectionalKeys:
    salt, th = _fixed(n_s, n_r), _fixed(th)

    def expand(label: bytes) -> bytes:
        return HKDF(hashes.SHA256(), KEY_SIZE, salt, label + th).derive(z)

    return DirectionalKeys(expand(b"PyVault-v2/key/s2r"), expand(b"PyVault-v2/key/r2s"))


# ---------------------------------------------------------------- records


class _RecordState:
    """Key, direction and counter shared by both ends of one direction."""

    def __init__(self, key: bytes, direction: bytes, th: bytes) -> None:
        if len(key) != KEY_SIZE:
            raise ValueError("key must be 32 bytes")
        if direction not in (DIRECTION_S2R, DIRECTION_R2S):
            raise ValueError("unknown direction")
        self._aead: AESGCM | None = AESGCM(key)
        self._direction = direction
        self._th = _fixed(th)
        self._seq = 0
        self._payload_bytes = 0

    def destroy(self) -> None:
        """Drop the key reference. (Python cannot guarantee that memory is erased.)"""
        self._aead = None

    def _usable(self) -> AESGCM:
        if self._aead is None:
            raise ProtocolError("secure session is closed")
        return self._aead

    def _check_caps(self, t: MsgType, plaintext_len: int) -> None:
        if self._seq >= MAX_RECORDS_PER_DIRECTION:
            raise ProtocolError("record limit reached")
        if t is MsgType.DATA_CHUNK and self._payload_bytes + plaintext_len > MAX_PAYLOAD_BYTES:
            raise ProtocolError("payload limit reached")

    def _nonce(self) -> bytes:
        return _NONCE.pack(self._direction, self._seq)

    def _aad(self, t: MsgType, body_len: int) -> bytes:
        return _AAD.pack(b"PV2", WIRE_VERSION, self._th, self._direction, body_len, t, self._seq)

    def _advance(self, t: MsgType, plaintext_len: int) -> None:
        self._seq += 1
        if t is MsgType.DATA_CHUNK:
            self._payload_bytes += plaintext_len


class RecordSealer(_RecordState):
    def seal(self, t: MsgType, plaintext: bytes) -> bytes:
        """Encrypt one record and return the complete frame body."""
        aead = self._usable()
        limit = CHUNK_SIZE if t is MsgType.DATA_CHUNK else MAX_CONTROL_PLAINTEXT
        if not 1 <= len(plaintext) <= limit:
            raise ValueError("record plaintext has an invalid size")
        header = protected_header(t, self._seq)
        try:
            self._check_caps(t, len(plaintext))
            body_len = PROTECTED_HEADER_SIZE + len(plaintext) + TAG_SIZE
            nonce, aad = self._nonce(), self._aad(t, body_len)
            self._advance(t, len(plaintext))  # before encrypting: this nonce is now spent
            return header + aead.encrypt(nonce, plaintext, aad)
        except BaseException:
            self.destroy()
            raise


class RecordOpener(_RecordState):
    def open(self, body: bytes) -> tuple[MsgType, bytes]:
        """Verify and decrypt one frame body. Any failure closes this direction for good."""
        aead = self._usable()
        try:
            t, seq, ciphertext = split_protected(body)
            if seq != self._seq:
                raise AuthenticationError("unexpected record counter")
            self._check_caps(t, len(ciphertext) - TAG_SIZE)
            try:
                plaintext = aead.decrypt(self._nonce(), ciphertext, self._aad(t, len(body)))
            except InvalidTag:
                raise AuthenticationError("record authentication failed") from None
            self._advance(t, len(plaintext))
            return t, plaintext
        except BaseException:
            self.destroy()
            raise
