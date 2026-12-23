"""One encrypted file transfer over an established transport.

    sender:    handshake -> SAS -> METADATA -> DATA_CHUNK... -> TRANSFER_DONE -> wait for result
    receiver:  handshake -> SAS -> METADATA -> DATA_CHUNK... -> verify -> publish -> send result

Security invariants (docs/protocol.md §4 and §7):
* Nothing about the file is sent or accepted before both users confirmed the safety code.
* The receiver accepts exactly the announced sizes in the announced order, and publishes the
  file only if the SHA-256 matches.
* The sender reports success only after an authenticated OK from the receiver.
* Every failure ends the session. Nothing is retried or resumed.

The engine knows nothing about the user interface: it only calls the given callbacks.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import re
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any, TypeVar

from .config import CHUNK_SIZE, MAX_CONTROL_PLAINTEXT, MAX_PAYLOAD_BYTES, RESULT_TIMEOUT_S
from .exceptions import (
    AuthenticationError,
    DeliveryUnconfirmedError,
    FileSafetyError,
    IntegrityError,
    ProtocolError,
    PyVaultError,
)
from .file_manager import PartFile, SourceFile, chunk_count
from .handshake import AskUser, SecureSession, run_handshake
from .protocol import MsgType, Role
from .transport import Transport

MAX_TRANSFER_S = 24 * 3600.0  # the sender listens for an early refusal during the whole transfer
REASON_WAIT_S = 2.0  # after a failed send, time allowed for the peer's reason to arrive
DRAIN_TIMEOUT_S = 5.0
UNCONFIRMED = "the file was sent, but the receiver did not confirm it; ask them to check"

Progress = Callable[[int, int], None]
"""progress(bytes_done, bytes_total)"""

T = TypeVar("T")

# One thread is enough, since a transfer does one disk operation at a time. The default pool
# grows to about 20 threads, and each one costs memory.
_DISK = ThreadPoolExecutor(max_workers=1, thread_name_prefix="pyvault-disk")


@dataclass(frozen=True)
class Metadata:
    filename: str
    size: int


@dataclass(frozen=True)
class SendResult:
    size: int
    sha256: str


@dataclass(frozen=True)
class ReceiveResult:
    path: Path
    size: int
    sha256: str
    acknowledged: bool  # False if the sender could not be told that the file is safe


# ---------------------------------------------------------------- control messages


def _encode(**fields: str | int) -> bytes:
    return json.dumps(fields, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def _unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out = dict(pairs)
    if len(out) != len(pairs):
        raise ValueError("duplicate key")
    return out


def _no_number(_: str) -> None:
    raise ValueError("number not allowed")


def _decode(plaintext: bytes, fields: dict[str, type]) -> dict[str, Any]:
    """Strict JSON: exactly ``fields``, exact types, no duplicates, floats or negatives."""
    try:
        if len(plaintext) > MAX_CONTROL_PLAINTEXT:
            raise ValueError("too large")
        msg = json.loads(
            plaintext.decode("utf-8"),
            object_pairs_hook=_unique,
            parse_float=_no_number,
            parse_constant=_no_number,
        )
    except (ValueError, RecursionError) as exc:  # includes JSON and UTF-8 errors
        raise ProtocolError("malformed control message") from exc
    if not isinstance(msg, dict) or msg.keys() != fields.keys():
        raise ProtocolError("malformed control message")
    for key, kind in fields.items():
        # "type(...) is" and not isinstance: True is an int in Python.
        if type(msg[key]) is not kind or (kind is int and msg[key] < 0):
            raise ProtocolError("malformed control message")
    return msg


def parse_metadata(plaintext: bytes) -> Metadata:
    msg = _decode(plaintext, {"filename": str, "size": int, "total_chunks": int})
    if msg["size"] > MAX_PAYLOAD_BYTES or msg["total_chunks"] != chunk_count(msg["size"]):
        raise ProtocolError("inconsistent file size")
    return Metadata(msg["filename"], msg["size"])


def parse_done(plaintext: bytes) -> tuple[str, int, int]:
    msg = _decode(plaintext, {"sha256": str, "size": int, "chunks": int})
    if not re.fullmatch(r"[0-9a-f]{64}", msg["sha256"]):
        raise ProtocolError("malformed digest")
    return msg["sha256"], msg["size"], msg["chunks"]


def _failure(status: str) -> PyVaultError:
    if status in ("HASH_MISMATCH", "SIZE_MISMATCH"):
        return IntegrityError("the receiver got a damaged file and deleted it")
    if status == "IO_ERROR":
        return FileSafetyError("the receiver could not save the file")
    if status == "REJECTED":
        return FileSafetyError("the receiver cannot accept this file (name or free space)")
    return ProtocolError("unknown transfer result")


# ---------------------------------------------------------------- helpers


async def _in_thread(fn: Callable[..., T], *args: Any) -> T:
    """Run blocking disk work. If cancelled, even repeatedly, wait for it to end first, so that
    cleanup never runs while the thread still uses the file."""
    task = asyncio.get_running_loop().run_in_executor(_DISK, fn, *args)
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        while not task.done():
            with contextlib.suppress(asyncio.CancelledError):
                await asyncio.wait({task})
        task.exception()  # mark a failure as seen: the cancellation matters more
        raise


def _quiet(_done: int, _total: int) -> None:
    pass


# ---------------------------------------------------------------- sender


async def send_file(
    transport: Transport, source: SourceFile, ask: AskUser, progress: Progress = _quiet
) -> SendResult:
    """Send ``source`` and return only once the receiver confirmed a verified copy."""
    session = await run_handshake(transport, Role.SENDER)
    await session.confirm_sas(ask)
    # Listening from the start lets the receiver stop a long transfer early, for example when
    # its disk is full.
    answer = asyncio.ensure_future(session.receive({MsgType.TRANSFER_RESULT}, MAX_TRANSFER_S))
    try:
        await _stream(session, source, answer, progress)
        return SendResult(source.size, source.digest())
    except asyncio.CancelledError:
        await session.abort("cancelled")
        raise
    except FileSafetyError:
        await session.abort("io_error")
        raise
    finally:
        answer.cancel()
        await asyncio.gather(answer, return_exceptions=True)
        await session.close()


async def _stream(
    session: SecureSession,
    source: SourceFile,
    answer: asyncio.Future[tuple[MsgType, bytes]],
    progress: Progress,
) -> None:
    chunks = chunk_count(source.size)
    done_sent = False
    try:
        await session.send(
            MsgType.METADATA,
            _encode(filename=source.name, size=source.size, total_chunks=chunks),
        )
        sent = 0
        progress(0, source.size)
        while not answer.done() and (chunk := await _in_thread(source.read_chunk)):
            await session.send(MsgType.DATA_CHUNK, chunk)
            sent += len(chunk)
            progress(sent, source.size)
        if not answer.done():
            done_sent = True  # from here on the receiver might have saved the file
            await session.send(
                MsgType.TRANSFER_DONE,
                _encode(sha256=source.digest(), size=source.size, chunks=chunks),
            )
    except ProtocolError:
        # The receiver may have stopped on purpose: prefer its reason to "connection lost".
        await asyncio.wait({answer}, timeout=REASON_WAIT_S)
        if not answer.done():
            if done_sent:
                raise DeliveryUnconfirmedError(UNCONFIRMED) from None
            raise
    else:
        await asyncio.wait({answer}, timeout=RESULT_TIMEOUT_S)
        if not answer.done():
            raise DeliveryUnconfirmedError(UNCONFIRMED)
    _check_answer(answer, done_sent)


def _check_answer(answer: asyncio.Future[tuple[MsgType, bytes]], done_sent: bool) -> None:
    try:
        _, plaintext = answer.result()
    except (ProtocolError, AuthenticationError):
        # Even an authenticated ABORT proves nothing here: the receiver may have been stopped
        # just after it saved the file.
        if done_sent:
            raise DeliveryUnconfirmedError(UNCONFIRMED) from None
        raise
    status = _decode(plaintext, {"status": str})["status"]
    if status != "OK":
        raise _failure(status)
    if not done_sent:
        raise ProtocolError("the receiver confirmed a file that was not fully sent")


# ---------------------------------------------------------------- receiver


async def receive_file(
    transport: Transport,
    folder: Path,
    ask: AskUser,
    progress: Progress = _quiet,
    on_metadata: Callable[[Metadata], None] = lambda _: None,
    on_saved: Callable[[Path], None] = lambda _: None,
) -> ReceiveResult:
    """Receive one file into ``folder``. The final name appears only after verification.

    ``on_saved`` is called as soon as the file has its final name, even if a cancellation then
    keeps this function from returning.
    """
    session = await run_handshake(transport, Role.RECEIVER)
    await session.confirm_sas(ask)
    try:
        _, plaintext = await session.receive({MsgType.METADATA})
        meta = parse_metadata(plaintext)
        path, digest = await _save(session, folder, meta, progress, on_metadata, on_saved)
        acknowledged = True
        try:
            await session.send(MsgType.TRANSFER_RESULT, _encode(status="OK"))
        except ProtocolError:
            acknowledged = False  # the file itself is complete and verified
        return ReceiveResult(path, meta.size, digest, acknowledged)
    except asyncio.CancelledError:
        await session.abort("cancelled")
        raise
    except ProtocolError:
        await session.abort("protocol_error")
        raise
    finally:
        await session.close()


async def _save(
    session: SecureSession,
    folder: Path,
    meta: Metadata,
    progress: Progress,
    on_metadata: Callable[[Metadata], None],
    on_saved: Callable[[Path], None],
) -> tuple[Path, str]:
    refusal = "REJECTED"
    part: PartFile | None = None
    try:
        part = PartFile(folder, meta.filename, meta.size)
        await _in_thread(part.create)
        refusal = "IO_ERROR"
        on_metadata(meta)  # after PartFile checked the name, so it is safe to display
        received = 0
        progress(0, meta.size)
        while received < meta.size:
            _, chunk = await session.receive({MsgType.DATA_CHUNK})
            if len(chunk) != min(CHUNK_SIZE, meta.size - received):
                raise ProtocolError("unexpected chunk size")
            await _in_thread(part.write, chunk)
            received += len(chunk)
            progress(received, meta.size)
        _, plaintext = await session.receive({MsgType.TRANSFER_DONE})
        digest, size, chunks = parse_done(plaintext)
        if (size, chunks) != (meta.size, chunk_count(meta.size)):
            await _refuse(session, "SIZE_MISMATCH")
            raise IntegrityError("the file size does not match; nothing was saved")
        if digest != part.digest():
            await _refuse(session, "HASH_MISMATCH")
            raise IntegrityError("the file is damaged (SHA-256 mismatch); nothing was saved")
        return await _in_thread(part.publish), digest
    except FileSafetyError:
        await _refuse(session, refusal)
        raise
    finally:
        if part is not None:
            part.discard()
            if part.published is not None:
                on_saved(part.published)


async def _refuse(session: SecureSession, status: str) -> None:
    """Tell the sender why, then discard what is still on its way.

    Closing a TCP socket with unread data resets the connection, and the reset could destroy
    the status before the sender reads it.
    """
    with contextlib.suppress(PyVaultError, TimeoutError):
        async with asyncio.timeout(DRAIN_TIMEOUT_S):
            await session.send(MsgType.TRANSFER_RESULT, _encode(status=status))
            while True:
                await session.receive({MsgType.DATA_CHUNK, MsgType.TRANSFER_DONE})
