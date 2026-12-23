"""PyVault wire v2 framing and fixed-width handshake bodies.

This module knows byte layouts only. It never encrypts, decrypts or touches files.

Outer frame:      uint32_be(body_length) || body          (length excludes its own 4 bytes)
Handshake body:   0x01 || ver_u8 || suite_u8 || role_u8 || phase_u8 || value_32   (37 bytes)
Commit body:      0x08 || commitment_32                                             (33 bytes)
Protected body:   type_u8 || seq_u64_be || ciphertext || tag_16

Security invariants:
* A length is validated against MIN/MAX for its type *before* the body is read.
* Every read has a deadline; EOF at either stage is a ProtocolError, never a partial frame.
"""

from __future__ import annotations

import asyncio
import struct
from dataclasses import dataclass
from enum import IntEnum

from .config import (
    CHUNK_SIZE,
    FRAME_READ_TIMEOUT_S,
    LENGTH_PREFIX_SIZE,
    MAX_BODY_SIZE,
    MAX_CONTROL_PLAINTEXT,
    PROTECTED_HEADER_SIZE,
    SUITE_X25519_HKDF_SHA256_AES256GCM,
    TAG_SIZE,
    WIRE_VERSION,
)
from .exceptions import ConnectionLostError, ProtocolError

_LEN = struct.Struct("!I")
_SEQ = struct.Struct("!Q")


class MsgType(IntEnum):
    HANDSHAKE = 0x01
    SAS_CONFIRM = 0x02
    METADATA = 0x03
    DATA_CHUNK = 0x04
    TRANSFER_DONE = 0x05
    TRANSFER_RESULT = 0x06
    ABORT = 0x07
    HANDSHAKE_COMMIT = 0x08


PROTECTED_TYPES = frozenset(
    {
        MsgType.SAS_CONFIRM,
        MsgType.METADATA,
        MsgType.DATA_CHUNK,
        MsgType.TRANSFER_DONE,
        MsgType.TRANSFER_RESULT,
        MsgType.ABORT,
    }
)


class Role(IntEnum):
    SENDER = 0x53  # "S"
    RECEIVER = 0x52  # "R"


class Phase(IntEnum):
    KEY = 1
    NONCE = 2


HANDSHAKE_VALUE_SIZE = 32
HANDSHAKE_BODY_SIZE = 1 + 1 + 1 + 1 + 1 + HANDSHAKE_VALUE_SIZE  # 37
COMMIT_BODY_SIZE = 1 + 32  # 33
SAS_CONFIRM_PLAINTEXT = b"CONFIRMED"


def _protected_size_bounds(t: MsgType) -> tuple[int, int]:
    """(min, max) body size for a protected record of type t."""
    overhead = PROTECTED_HEADER_SIZE + TAG_SIZE
    if t is MsgType.SAS_CONFIRM:
        n = overhead + len(SAS_CONFIRM_PLAINTEXT)
        return n, n
    if t is MsgType.DATA_CHUNK:
        return overhead + 1, overhead + CHUNK_SIZE
    return overhead + 2, overhead + MAX_CONTROL_PLAINTEXT  # JSON control: at least "{}"


def body_bounds(type_byte: int) -> tuple[int, int]:
    try:
        t = MsgType(type_byte)
    except ValueError as exc:
        raise ProtocolError("unknown message type") from exc
    if t is MsgType.HANDSHAKE:
        return HANDSHAKE_BODY_SIZE, HANDSHAKE_BODY_SIZE
    if t is MsgType.HANDSHAKE_COMMIT:
        return COMMIT_BODY_SIZE, COMMIT_BODY_SIZE
    return _protected_size_bounds(t)


def validate_body(body: bytes) -> MsgType:
    """Check a complete body's type and size. Returns the type."""
    if not body:
        raise ProtocolError("empty frame body")
    if len(body) > MAX_BODY_SIZE:
        raise ProtocolError("frame body too large")
    lo, hi = body_bounds(body[0])
    if not lo <= len(body) <= hi:
        raise ProtocolError("frame size inconsistent with type")
    return MsgType(body[0])


def encode_frame(body: bytes) -> bytes:
    validate_body(body)
    return _LEN.pack(len(body)) + body


def decode_frame(frame: bytes) -> bytes:
    """Decode exactly one complete frame (used for one-frame-per-WebSocket-message relay)."""
    if len(frame) < LENGTH_PREFIX_SIZE + 1:
        raise ProtocolError("frame too short")
    (length,) = _LEN.unpack_from(frame)
    if length != len(frame) - LENGTH_PREFIX_SIZE:
        raise ProtocolError("frame length prefix mismatch")
    body = frame[LENGTH_PREFIX_SIZE:]
    validate_body(body)
    return body


async def read_frame(reader: asyncio.StreamReader, timeout: float = FRAME_READ_TIMEOUT_S) -> bytes:
    """Read one frame from a TCP stream: exactly 4 bytes, validate, then exactly the body."""
    try:
        async with asyncio.timeout(timeout):
            prefix = await reader.readexactly(LENGTH_PREFIX_SIZE)
            (length,) = _LEN.unpack(prefix)
            if length == 0 or length > MAX_BODY_SIZE:
                raise ProtocolError("invalid frame length")
            first = await reader.readexactly(1)
            lo, hi = body_bounds(first[0])
            if not lo <= length <= hi:
                raise ProtocolError("frame size inconsistent with type")
            rest = await reader.readexactly(length - 1)
    except asyncio.IncompleteReadError as exc:
        raise ConnectionLostError(
            "connection closed mid-frame" if exc.partial else "peer closed"
        ) from exc
    except TimeoutError as exc:
        raise ConnectionLostError("frame read timed out") from exc
    return first + rest


# ---------------------------------------------------------------- handshake bodies


@dataclass(frozen=True)
class HandshakeMsg:
    version: int
    suite: int
    role: Role
    phase: Phase
    value: bytes  # public key (KEY phase) or nonce (NONCE phase), 32 bytes


def encode_handshake(role: Role, phase: Phase, value: bytes) -> bytes:
    if len(value) != HANDSHAKE_VALUE_SIZE:
        raise ValueError("handshake value must be 32 bytes")
    return (
        bytes([MsgType.HANDSHAKE, WIRE_VERSION, SUITE_X25519_HKDF_SHA256_AES256GCM, role, phase])
        + value
    )


def parse_handshake(body: bytes) -> HandshakeMsg:
    """Parse and strictly validate a HANDSHAKE body. Unknown version/suite/role/phase -> reject."""
    if len(body) != HANDSHAKE_BODY_SIZE or body[0] != MsgType.HANDSHAKE:
        raise ProtocolError("malformed handshake")
    version, suite, role_b, phase_b = body[1], body[2], body[3], body[4]
    if version != WIRE_VERSION:
        raise ProtocolError("unsupported wire version")
    if suite != SUITE_X25519_HKDF_SHA256_AES256GCM:
        raise ProtocolError("unsupported cipher suite")
    try:
        role, phase = Role(role_b), Phase(phase_b)
    except ValueError as exc:
        raise ProtocolError("bad handshake role or phase") from exc
    return HandshakeMsg(version, suite, role, phase, body[5:])


def encode_commit(commitment: bytes) -> bytes:
    if len(commitment) != 32:
        raise ValueError("commitment must be 32 bytes")
    return bytes([MsgType.HANDSHAKE_COMMIT]) + commitment


def parse_commit(body: bytes) -> bytes:
    if len(body) != COMMIT_BODY_SIZE or body[0] != MsgType.HANDSHAKE_COMMIT:
        raise ProtocolError("malformed commitment")
    return body[1:]


# ---------------------------------------------------------------- protected header


def protected_header(t: MsgType, seq: int) -> bytes:
    if t not in PROTECTED_TYPES:
        raise ValueError("not a protected type")
    return bytes([t]) + _SEQ.pack(seq)


def split_protected(body: bytes) -> tuple[MsgType, int, bytes]:
    """Return (type, seq, ciphertext||tag) from a validated protected body."""
    t = validate_body(body)
    if t not in PROTECTED_TYPES:
        raise ProtocolError("expected a protected record")
    (seq,) = _SEQ.unpack_from(body, 1)
    return t, seq, body[PROTECTED_HEADER_SIZE:]
