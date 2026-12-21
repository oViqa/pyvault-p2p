"""Framing: bounded, deterministic rejection of malformed input."""

from __future__ import annotations

import asyncio
import struct

import pytest
from hypothesis import given
from hypothesis import strategies as st

from pyvault.config import CHUNK_SIZE, MAX_BODY_SIZE, MAX_FRAME_SIZE
from pyvault.exceptions import ProtocolError
from pyvault.protocol import (
    HANDSHAKE_BODY_SIZE,
    MsgType,
    Phase,
    Role,
    decode_frame,
    encode_commit,
    encode_frame,
    encode_handshake,
    parse_commit,
    parse_handshake,
    protected_header,
    read_frame,
    split_protected,
)


def data_body(n: int, seq: int = 0) -> bytes:
    return protected_header(MsgType.DATA_CHUNK, seq) + bytes(n) + bytes(16)


def test_full_chunk_sizes_match_spec() -> None:
    body = data_body(CHUNK_SIZE)
    assert len(body) == 65_561 == MAX_BODY_SIZE
    assert len(encode_frame(body)) == 65_565 == MAX_FRAME_SIZE


def test_roundtrip_and_split() -> None:
    body = data_body(10, seq=7)
    assert decode_frame(encode_frame(body)) == body
    t, seq, ct = split_protected(body)
    assert (t, seq, len(ct)) == (MsgType.DATA_CHUNK, 7, 26)


@pytest.mark.parametrize(
    "body",
    [
        b"",
        b"\x99" + bytes(40),  # unknown type
        data_body(CHUNK_SIZE + 1),  # oversize chunk
        bytes([MsgType.DATA_CHUNK]) + bytes(24),  # empty chunk payload
        bytes([MsgType.HANDSHAKE]) + bytes(10),  # wrong handshake length
        bytes([MsgType.SAS_CONFIRM]) + bytes(40),  # wrong confirm length
    ],
)
def test_invalid_bodies_rejected(body: bytes) -> None:
    with pytest.raises(ProtocolError):
        decode_frame(struct.pack("!I", len(body)) + body)


def test_prefix_mismatch_rejected() -> None:
    body = data_body(5)
    with pytest.raises(ProtocolError):
        decode_frame(struct.pack("!I", len(body) + 1) + body)


def _reader(*chunks: bytes, eof: bool = True) -> asyncio.StreamReader:
    r = asyncio.StreamReader()
    for c in chunks:
        r.feed_data(c)
    if eof:
        r.feed_eof()
    return r


async def test_fragmented_and_coalesced_frames() -> None:
    f1, f2 = encode_frame(data_body(3, 0)), encode_frame(data_body(4, 1))
    stream = f1 + f2
    r = _reader(*[stream[i : i + 1] for i in range(len(stream))])  # one byte at a time
    assert await read_frame(r, 1) == f1[4:]
    assert await read_frame(r, 1) == f2[4:]
    r2 = _reader(stream)  # both frames in one segment
    assert await read_frame(r2, 1) == f1[4:]
    assert await read_frame(r2, 1) == f2[4:]


@pytest.mark.parametrize(
    "raw",
    [
        b"\x00\x00",  # truncated prefix
        struct.pack("!I", 0),  # zero length
        struct.pack("!I", MAX_BODY_SIZE + 1),  # oversized, rejected before reading body
        struct.pack("!I", 50) + bytes([MsgType.DATA_CHUNK]) + bytes(10),  # truncated body
        struct.pack("!I", 50) + b"\x42",  # unknown type
        struct.pack("!I", 60) + bytes([MsgType.HANDSHAKE]),  # length inconsistent with type
    ],
)
async def test_stream_rejections(raw: bytes) -> None:
    with pytest.raises(ProtocolError):
        await read_frame(_reader(raw), 1)


async def test_incomplete_read_times_out() -> None:
    r = _reader(struct.pack("!I", 30) + bytes([MsgType.DATA_CHUNK]), eof=False)
    with pytest.raises(ProtocolError, match="timed out"):
        await read_frame(r, 0.05)


def test_handshake_encoding_is_fixed_width() -> None:
    body = encode_handshake(Role.SENDER, Phase.KEY, bytes(range(32)))
    assert len(body) == HANDSHAKE_BODY_SIZE == 37
    msg = parse_handshake(body)
    assert msg.role is Role.SENDER and msg.phase is Phase.KEY and msg.value == bytes(range(32))
    assert parse_commit(encode_commit(b"\x01" * 32)) == b"\x01" * 32


@pytest.mark.parametrize("index,value", [(1, 1), (1, 3), (2, 2), (3, 0x41), (4, 9)])
def test_handshake_rejects_version_suite_role_phase(index: int, value: int) -> None:
    body = bytearray(encode_handshake(Role.RECEIVER, Phase.NONCE, bytes(32)))
    body[index] = value
    with pytest.raises(ProtocolError):
        parse_handshake(bytes(body))


@given(st.binary(max_size=200))
def test_decode_frame_never_crashes(data: bytes) -> None:
    try:
        decode_frame(data)
    except ProtocolError:
        pass
