"""Whole transfers: success on real transports, and every way a peer or the disk can fail."""

from __future__ import annotations

import asyncio
import errno
import hashlib
import json
import os
import shutil
import threading
from pathlib import Path

import pytest
from test_handshake import MemoryTransport, both, no, pipe, yes

from pyvault import peer_transfer as pt
from pyvault.config import CHUNK_SIZE
from pyvault.exceptions import (
    AuthenticationError,
    ConnectivityError,
    DeclinedError,
    DeliveryUnconfirmedError,
    FileSafetyError,
    IntegrityError,
    PeerAbortedError,
    ProtocolError,
)
from pyvault.file_manager import PartFile, SourceFile
from pyvault.handshake import SecureSession, run_handshake
from pyvault.peer_transfer import ReceiveResult, SendResult, receive_file, send_file
from pyvault.protocol import MsgType, Role
from pyvault.transport import host_session, join_session, open_listener, sender_establish


@pytest.fixture
def out(tmp_path: Path) -> Path:
    (tmp_path / "out").mkdir()
    return tmp_path / "out"


def make_source(tmp_path: Path, size: int, name: str = "demo.bin") -> tuple[SourceFile, bytes]:
    data = os.urandom(size)
    (tmp_path / name).write_bytes(data)
    return SourceFile(tmp_path / name), data


async def paths(url: str, mode: str, access: str | None = None):
    room: asyncio.Future[str] = asyncio.get_running_loop().create_future()
    quiet = lambda _: None  # noqa: E731
    host = asyncio.ensure_future(
        host_session(url, mode, "127.0.0.1", None, access, quiet, room.set_result)
    )
    joined = await join_session(url, await room, mode, ["127.0.0.0/8"], access, quiet)
    return await host, joined


# ---------------------------------------------------------------- success


@pytest.mark.parametrize("size", [0, 1, 65_535, 65_536, 65_537])
async def test_edge_sizes(tmp_path: Path, out: Path, size: int) -> None:
    source, data = make_source(tmp_path, size)
    a, b = pipe()
    seen: list[tuple[int, int]] = []
    s, r = await both(
        send_file(a, source, yes), receive_file(b, out, yes, lambda *p: seen.append(p))
    )
    assert s == SendResult(size, hashlib.sha256(data).hexdigest())
    assert r == ReceiveResult(out / "demo.bin", size, s.sha256, True)
    assert r.path.read_bytes() == data
    assert [p.name for p in out.iterdir()] == ["demo.bin"]
    assert seen[-1] == (size, size)
    assert a.closed and b.closed


async def test_disk_work_uses_one_thread(tmp_path: Path, out: Path, monkeypatch) -> None:
    """The default thread pool grew to 20 threads and pushed memory over the 50 MB limit."""
    names = set()
    real_write = PartFile.write

    def write(self: PartFile, data: bytes) -> None:
        names.add(threading.current_thread().name)
        real_write(self, data)

    monkeypatch.setattr(PartFile, "write", write)
    source, _ = make_source(tmp_path, 5 * 2**20)
    a, b = pipe()
    await both(send_file(a, source, yes), receive_file(b, out, yes))
    assert names == {"pyvault-disk_0"}


async def test_record_order_matches_the_spec_example(tmp_path: Path, out: Path) -> None:
    source, _ = make_source(tmp_path, 65_537)
    a, b = pipe()
    await both(send_file(a, source, yes), receive_file(b, out, yes))
    assert [f[0] for f in a.sent] == [1, 1, 2, 3, 4, 4, 5]
    assert [f[0] for f in b.sent] == [1, 8, 1, 2, 6]


@pytest.mark.parametrize("mode", ["direct", "relay", "auto"])
async def test_transfer_over_real_transports(live, tmp_path: Path, out: Path, mode: str) -> None:
    source, data = make_source(tmp_path, 3 * 2**20 + 7)
    a, b = await paths(live.url, mode)
    assert a.kind == b.kind == ("relay" if mode == "relay" else "direct")
    s, r = await both(send_file(a, source, yes), receive_file(b, out, yes))
    assert isinstance(s, SendResult) and r.acknowledged
    assert r.path.read_bytes() == data
    await asyncio.sleep(0.05)
    assert live.relay.active_sessions == 0


async def test_50_mb(live, tmp_path: Path, out: Path) -> None:
    source, data = make_source(tmp_path, 50_000_000)
    a, b = await paths(live.url, "relay")
    _, r = await asyncio.gather(send_file(a, source, yes), receive_file(b, out, yes))
    assert r.sha256 == hashlib.sha256(data).hexdigest()
    assert r.path.stat().st_size == len(data)


# ---------------------------------------------------------------- refusals and damage


@pytest.mark.parametrize(("ask_s", "ask_r"), [(no, yes), (yes, no)])
async def test_refused_code_reveals_nothing(tmp_path: Path, out: Path, ask_s, ask_r) -> None:
    source, _ = make_source(tmp_path, 10)
    a, b = pipe()
    s, r = await both(send_file(a, source, ask_s), receive_file(b, out, ask_r))
    assert isinstance(s, DeclinedError) and isinstance(r, DeclinedError)
    assert MsgType.METADATA not in [f[0] for f in a.sent]
    assert not list(out.iterdir())


async def test_tampered_chunk_saves_nothing(tmp_path: Path, out: Path) -> None:
    source, _ = make_source(tmp_path, 200_000)
    a, b = pipe()
    a.tamper = lambda f: f[:-1] + bytes([f[-1] ^ 1]) if f[0] == MsgType.DATA_CHUNK else f
    s, r = await both(send_file(a, source, yes), receive_file(b, out, yes))
    assert isinstance(s, ProtocolError)
    assert isinstance(r, AuthenticationError)
    assert not list(out.iterdir())


async def test_disk_full_is_reported_to_both(live, tmp_path: Path, out: Path, monkeypatch) -> None:
    """Over real TCP with data still in flight: the reason must survive the disconnection."""
    source, _ = make_source(tmp_path, 20 * 2**20)

    def full(self: PartFile, data: bytes) -> None:
        raise FileSafetyError(f"cannot write the file: {os.strerror(errno.ENOSPC)}")

    monkeypatch.setattr(PartFile, "write", full)
    a, b = await paths(live.url, "direct")
    s, r = await both(send_file(a, source, yes), receive_file(b, out, yes))
    assert isinstance(r, FileSafetyError)
    assert isinstance(s, FileSafetyError) and "receiver could not save" in str(s)
    assert not list(out.iterdir())


async def test_no_free_space_is_a_rejection(tmp_path: Path, out: Path, monkeypatch) -> None:
    monkeypatch.setattr("pyvault.file_manager.FREE_SPACE_MARGIN", 2**60)
    source, _ = make_source(tmp_path, 100_000)
    a, b = pipe()
    s, r = await both(send_file(a, source, yes), receive_file(b, out, yes))
    assert isinstance(r, FileSafetyError)
    assert isinstance(s, FileSafetyError) and "cannot accept" in str(s)


async def test_source_changed_while_sending(tmp_path: Path, out: Path) -> None:
    source, _ = make_source(tmp_path, 200_000)
    os.truncate(tmp_path / "demo.bin", 100_000)
    a, b = pipe()
    s, r = await both(send_file(a, source, yes), receive_file(b, out, yes))
    assert isinstance(s, FileSafetyError)
    assert isinstance(r, PeerAbortedError)
    assert not list(out.iterdir())


@pytest.mark.parametrize("victim", ["sender", "receiver"])
async def test_cancel_cleans_up_and_tells_the_peer(tmp_path: Path, out: Path, victim: str) -> None:
    source, _ = make_source(tmp_path, 40 * 2**20)
    a, b = pipe()
    started = asyncio.Event()

    def progress(done: int, _: int) -> None:
        if done:
            started.set()

    tasks = {
        "sender": asyncio.ensure_future(send_file(a, source, yes)),
        "receiver": asyncio.ensure_future(receive_file(b, out, yes, progress)),
    }
    await asyncio.wait_for(started.wait(), 5)
    tasks[victim].cancel()
    results = dict(zip(tasks, await both(*tasks.values()), strict=True))
    assert isinstance(results.pop(victim), asyncio.CancelledError)
    assert isinstance(results.popitem()[1], ProtocolError)
    assert not list(out.iterdir())


class Gate:
    """Holds the disk thread inside one call, so that a cancellation arrives during it."""

    def __init__(self, real) -> None:
        self.real, self.entered, self.release = real, threading.Event(), threading.Event()

    def __call__(self, *args):
        self.entered.set()
        assert self.release.wait(5)
        return self.real(*args)


@pytest.mark.parametrize("times", [1, 2])
async def test_cancel_while_the_part_file_is_created(
    tmp_path: Path, out: Path, monkeypatch, times: int
) -> None:
    gate = Gate(shutil.disk_usage)
    monkeypatch.setattr("pyvault.file_manager.shutil.disk_usage", gate)
    source, _ = make_source(tmp_path, 10)
    a, b = pipe()
    sending = asyncio.ensure_future(send_file(a, source, yes))
    receiving = asyncio.ensure_future(receive_file(b, out, yes))
    assert await asyncio.to_thread(gate.entered.wait, 5)
    for _ in range(times):
        receiving.cancel()
        await asyncio.sleep(0.05)
    assert not receiving.done()  # cleanup must wait for the thread
    gate.release.set()
    _, r = await both(sending, receiving)
    assert isinstance(r, asyncio.CancelledError)
    assert not list(out.iterdir())


async def test_cancel_while_publishing_tells_the_truth(
    tmp_path: Path, out: Path, monkeypatch
) -> None:
    """The file is saved although the user pressed Ctrl+C: neither side may say otherwise."""
    gate = Gate(PartFile.publish)
    monkeypatch.setattr(PartFile, "publish", lambda self: gate(self))
    source, data = make_source(tmp_path, 10)
    a, b = pipe()
    saved: list[Path] = []
    sending = asyncio.ensure_future(send_file(a, source, yes))
    receiving = asyncio.ensure_future(receive_file(b, out, yes, on_saved=saved.append))
    assert await asyncio.to_thread(gate.entered.wait, 5)
    receiving.cancel()
    await asyncio.sleep(0.05)
    gate.release.set()
    s, r = await both(sending, receiving)
    assert isinstance(r, asyncio.CancelledError)
    assert saved == [out / "demo.bin"] and saved[0].read_bytes() == data
    assert isinstance(s, DeliveryUnconfirmedError)


# ---------------------------------------------------------------- lost result


async def test_tampered_result_is_unconfirmed(tmp_path: Path, out: Path) -> None:
    source, _ = make_source(tmp_path, 10)
    a, b = pipe()
    b.tamper = lambda f: f[:-1] + bytes([f[-1] ^ 1]) if f[0] == MsgType.TRANSFER_RESULT else f
    s, r = await both(send_file(a, source, yes), receive_file(b, out, yes))
    assert isinstance(s, DeliveryUnconfirmedError)
    assert r.path.exists()


async def test_lost_result_is_unconfirmed(tmp_path: Path, out: Path) -> None:
    source, _ = make_source(tmp_path, 10)
    a, b = pipe()
    real_send = b.send_frame

    async def lose_result(body: bytes) -> None:
        if body[0] == MsgType.TRANSFER_RESULT:
            raise ProtocolError("connection lost while sending")
        await real_send(body)

    b.send_frame = lose_result  # type: ignore[method-assign]
    s, r = await both(send_file(a, source, yes), receive_file(b, out, yes))
    assert isinstance(s, DeliveryUnconfirmedError)
    assert r.path.exists() and r.acknowledged is False


async def test_silent_receiver_is_unconfirmed(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(pt, "RESULT_TIMEOUT_S", 0.1)
    source, _ = make_source(tmp_path, 10)
    a, b = pipe()
    s, _ = await both(send_file(a, source, yes), confirmed(b, Role.RECEIVER))
    assert isinstance(s, DeliveryUnconfirmedError)


# ---------------------------------------------------------------- hostile peers


async def confirmed(transport: MemoryTransport, role: Role) -> SecureSession:
    session = await run_handshake(transport, role)
    await session.confirm_sas(yes)
    return session


def metadata(name: object = "x.bin", size: object = 5, chunks: object = 1) -> bytes:
    return json.dumps({"filename": name, "size": size, "total_chunks": chunks}).encode()


def done(data: bytes = b"hello", **changes: object) -> bytes:
    msg = {"sha256": hashlib.sha256(data).hexdigest(), "size": len(data), "chunks": 1}
    return json.dumps(msg | changes).encode()


async def attack(out: Path, *records: tuple[MsgType, bytes]) -> tuple[object, object]:
    """Authenticated but malicious sender. Returns (receiver outcome, status it reported)."""
    a, b = pipe()

    async def evil() -> object:
        session = await confirmed(a, Role.SENDER)
        for t, plaintext in records:
            await session.send(t, plaintext)
        _, answer = await session.receive({MsgType.TRANSFER_RESULT}, 3)
        await session.close()
        return json.loads(answer)["status"]

    status, outcome = await both(evil(), receive_file(b, out, yes))
    return outcome, status


CHUNK = (MsgType.DATA_CHUNK, b"hello")


@pytest.mark.parametrize(
    "name", ["../evil", "/etc/x", "a\\b", "NUL", "", "x\u202ecod.exe", "\ud800"]
)
async def test_hostile_names_are_rejected(tmp_path: Path, out: Path, name: str) -> None:
    outcome, status = await attack(out, (MsgType.METADATA, metadata(name)))
    assert isinstance(outcome, FileSafetyError)
    assert status == "REJECTED"
    assert [p.name for p in tmp_path.iterdir()] == ["out"] and not list(out.iterdir())


@pytest.mark.parametrize(
    "raw",
    [
        b"[]",
        b"{}",
        b"\xff\xfe",
        b"[" * 4096,
        metadata(size=-1, chunks=0),
        metadata(size=True),
        metadata(size=5.0),
        metadata(chunks=2),
        metadata(size=2**60, chunks=2**44),
        metadata(name=7),
        b'{"filename":"a","filename":"b","size":0,"total_chunks":0}',
        b'{"filename":"a","size":NaN,"total_chunks":0}',
        b'{"filename":"a","size":0,"total_chunks":0,"extra":1}',
    ],
)
async def test_malformed_metadata(out: Path, raw: bytes) -> None:
    outcome, status = await attack(out, (MsgType.METADATA, raw))
    assert isinstance(outcome, ProtocolError)
    assert isinstance(status, PeerAbortedError)
    assert not list(out.iterdir())


@pytest.mark.parametrize(
    "records",
    [
        [CHUNK],  # data before metadata
        [(MsgType.METADATA, metadata()), (MsgType.TRANSFER_DONE, done())],  # truncated
        [(MsgType.METADATA, metadata()), (MsgType.DATA_CHUNK, b"hell")],  # short chunk
        [(MsgType.METADATA, metadata()), (MsgType.DATA_CHUNK, b"hello!")],  # long chunk
        [(MsgType.METADATA, metadata()), CHUNK, CHUNK],  # more than announced
        [(MsgType.METADATA, metadata()), (MsgType.METADATA, metadata())],
        [(MsgType.METADATA, metadata()), CHUNK, (MsgType.TRANSFER_DONE, done(sha256="A" * 64))],
    ],
)
async def test_records_out_of_order_or_size(out: Path, records) -> None:
    outcome, _ = await attack(out, *records)
    assert isinstance(outcome, ProtocolError)
    assert not list(out.iterdir())


@pytest.mark.parametrize(
    ("final", "expected"),
    [
        (done(b"other"), "HASH_MISMATCH"),
        (done(size=6), "SIZE_MISMATCH"),
        (done(chunks=2), "SIZE_MISMATCH"),
    ],
)
async def test_wrong_digest_or_size(out: Path, final: bytes, expected: str) -> None:
    outcome, status = await attack(
        out, (MsgType.METADATA, metadata()), CHUNK, (MsgType.TRANSFER_DONE, final)
    )
    assert isinstance(outcome, IntegrityError)
    assert status == expected
    assert not list(out.iterdir())


@pytest.mark.parametrize(
    ("status", "error"),
    [
        ("HASH_MISMATCH", IntegrityError),
        ("IO_ERROR", FileSafetyError),
        ("REJECTED", FileSafetyError),
        ("OK", ProtocolError),  # claimed before the file was fully sent
        ("whatever", ProtocolError),
    ],
)
async def test_early_result_stops_the_sender(tmp_path: Path, status: str, error: type) -> None:
    source, _ = make_source(tmp_path, 50 * CHUNK_SIZE)
    a, b = pipe()

    async def receiver() -> None:
        session = await confirmed(b, Role.RECEIVER)
        await session.send(MsgType.TRANSFER_RESULT, json.dumps({"status": status}).encode())

    s, _ = await both(send_file(a, source, yes), receiver())
    assert isinstance(s, error)
    assert MsgType.TRANSFER_DONE not in [f[0] for f in a.sent]


# ---------------------------------------------------------------- path selection cleanup


async def test_accepted_connection_closed_if_path_selection_fails() -> None:
    """Security review open point: the unused direct connection must not stay open."""
    listener = await open_listener("127.0.0.1")
    reader, writer = await asyncio.open_connection("127.0.0.1", listener.port)
    await asyncio.wait_for(asyncio.shield(listener.accepted), 2)

    class Signaling:
        async def wait_path(self, _: float) -> str:
            raise ConnectivityError("peer left")

    with pytest.raises(ConnectivityError):
        await sender_establish(Signaling(), None, listener, "ws://unused")  # type: ignore[arg-type]
    assert await asyncio.wait_for(reader.read(), 2) == b""
    writer.close()
