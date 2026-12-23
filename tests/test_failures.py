"""M4: slow, stalled or vanished parties during a transfer, mostly over the live relay."""

from __future__ import annotations

import asyncio
import os
import re
import signal
import socket
import sys
from pathlib import Path

import pytest
from test_handshake import both, yes
from test_transfer import make_source, paths

from pyvault import relay as relay_module
from pyvault import transport as transport_module
from pyvault.config import FRAME_READ_TIMEOUT_S, RELAY_IDLE_TIMEOUT_S, ServerLimits
from pyvault.exceptions import ConnectivityError, ExitCode, ProtocolError
from pyvault.peer_transfer import RESULT_TIMEOUT_S, receive_file, send_file
from pyvault.protocol import MsgType, protected_header
from pyvault.transport import RelayTransport, TcpTransport, open_listener

BODY = protected_header(MsgType.DATA_CHUNK, 0) + bytes(65_536 + 16)


async def relay_pair(srv) -> tuple[RelayTransport, RelayTransport]:
    tokens = srv.relay.issue_pair()
    a, b = await asyncio.gather(*(RelayTransport.open(srv.url, t) for t in tokens))
    return a, b


async def flood(transport: RelayTransport | TcpTransport) -> None:
    while True:
        await transport.send_frame(BODY)


# ---------------------------------------------------------------- slow receiver


async def test_keepalive_does_not_cut_a_slow_receiver(live, monkeypatch) -> None:
    """Pongs wait behind unread data, so a late pong does not mean that the peer is gone."""
    monkeypatch.setattr(relay_module, "CLOSE_TIMEOUT_S", 0.3)
    a, b = await relay_pair(live)
    (session,) = live.relay._sessions.values()
    for ws in (a.ws, b.ws, *session.legs.values()):  # same keepalive, 100 times faster
        ws.keepalive_task.cancel()
        ws.ping_interval = 0.2
        ws.ping_timeout = None if ws.ping_timeout is None else 0.2
        ws.start_keepalive()
    sending = asyncio.create_task(flood(a))
    await asyncio.sleep(1.5)  # the receiver reads nothing: every buffer on the way is full
    for _ in range(300):
        assert await b.receive_frame(2) == BODY
    assert not sending.done()
    sending.cancel()
    await asyncio.gather(sending, return_exceptions=True)
    await asyncio.gather(a.close(), b.close())
    await asyncio.sleep(1)  # let the relay finish closing with the short timeout


@pytest.mark.slow
async def test_receiver_paused_for_45_s_with_real_timeouts(live, tmp_path: Path) -> None:
    source, data = make_source(tmp_path, 30 * 2**20)
    a, b = await paths(live.url, "relay")
    (tmp_path / "out").mkdir()
    real_receive, count = b.receive_frame, 0

    async def pausing(timeout: float = FRAME_READ_TIMEOUT_S) -> bytes:
        nonlocal count
        count += 1
        if count == 20:
            await asyncio.sleep(45)
        return await real_receive(timeout)

    b.receive_frame = pausing  # type: ignore[method-assign]
    s, r = await asyncio.gather(send_file(a, source, yes), receive_file(b, tmp_path / "out", yes))
    assert s.sha256 == r.sha256 and r.path.read_bytes() == data


def test_result_wait_outlasts_the_relay() -> None:
    """The sender must not give up while the relay may still be delivering the last chunks."""
    assert RESULT_TIMEOUT_S > RELAY_IDLE_TIMEOUT_S


# ---------------------------------------------------------------- stalled peer


async def test_stalled_peer_cannot_block_relay_send_or_close(make_server, monkeypatch) -> None:
    monkeypatch.setattr(transport_module, "FRAME_SEND_TIMEOUT_S", 0.3)
    monkeypatch.setattr(relay_module, "CLOSE_TIMEOUT_S", 0.3)
    srv = await make_server(ServerLimits(relay_idle_timeout_s=1))
    a, b = await relay_pair(srv)
    async with asyncio.timeout(8):
        with pytest.raises(ProtocolError, match="send timed out"):
            await flood(a)
        await a.close()
        await asyncio.sleep(3)
        assert srv.relay.active_sessions == 0  # the relay frees the slot too
        await b.close()


async def test_stalled_receiver_ends_the_transfer(live, tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(transport_module, "FRAME_SEND_TIMEOUT_S", 0.5)
    monkeypatch.setattr(relay_module, "CLOSE_TIMEOUT_S", 0.3)
    source, _ = make_source(tmp_path, 40 * 2**20)
    (tmp_path / "out").mkdir()
    a, b = await paths(live.url, "relay")
    real_receive, count = b.receive_frame, 0

    async def stalling(timeout: float = FRAME_READ_TIMEOUT_S) -> bytes:
        nonlocal count
        count += 1
        if count == 20:
            await asyncio.sleep(3600)
        return await real_receive(timeout)

    b.receive_frame = stalling  # type: ignore[method-assign]
    receiving = asyncio.create_task(receive_file(b, tmp_path / "out", yes))
    async with asyncio.timeout(10):
        with pytest.raises(ProtocolError, match="timed out"):
            await send_file(a, source, yes)
    receiving.cancel()
    await asyncio.gather(receiving, return_exceptions=True)
    assert not list((tmp_path / "out").iterdir())


# ---------------------------------------------------------------- lost connection


@pytest.mark.parametrize("mode", ["direct", "relay"])
async def test_lost_connection_is_a_connectivity_exit_code(live, tmp_path: Path, mode: str) -> None:
    """A cut cable is not an attack: exit code 4, not 5. It still never triggers a fallback."""
    source, _ = make_source(tmp_path, 40 * 2**20)
    (tmp_path / "out").mkdir()
    a, b = await paths(live.url, mode)

    def cut(done: int, _: int) -> None:
        if done > 2**20:
            for t in (a, b):
                raw = t.writer.transport if isinstance(t, TcpTransport) else t.ws.transport
                raw.abort()

    results = await both(send_file(a, source, yes), receive_file(b, tmp_path / "out", yes, cut))
    for error in results:
        assert isinstance(error, ProtocolError) and not isinstance(error, ConnectivityError)
        assert error.exit_code is ExitCode.CONNECTIVITY
    assert not list((tmp_path / "out").iterdir())


async def test_malformed_frame_keeps_the_protocol_exit_code() -> None:
    listener = await open_listener("127.0.0.1")
    _, writer = await asyncio.open_connection("127.0.0.1", listener.port)
    receiver = TcpTransport(*await listener.accepted)
    writer.write(bytes(4))
    with pytest.raises(ProtocolError) as caught:
        await receiver.receive_frame(2)
    assert caught.value.exit_code is ExitCode.AUTHENTICATION
    writer.close()
    await receiver.close()
    await listener.close()


@pytest.mark.skipif(sys.platform == "win32", reason="pseudo-terminals need POSIX")
@pytest.mark.parametrize(
    ("victim", "exit_codes"),  # of the sender and the receiver
    [
        ("service", [ExitCode.CONNECTIVITY, ExitCode.CONNECTIVITY]),
        ("sender", [130, ExitCode.AUTHENTICATION]),  # the other side gets an authenticated ABORT
        ("receiver", [ExitCode.AUTHENTICATION, 130]),
    ],
)
def test_interrupted_commands(tmp_path: Path, victim: str, exit_codes: list[int]) -> None:
    """Service killed, or Ctrl+C on one side, in the middle of a transfer."""
    from test_cli_transfer import Command

    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = str(probe.getsockname()[1])
    with (tmp_path / "big.bin").open("wb") as f:
        f.truncate(4 * 2**30)  # sparse: takes no disk space, and too long to finish first
    common = ("--server", f"ws://127.0.0.1:{port}", "--transport", "relay")
    started: list[Command] = []

    def run(*args: str) -> Command:
        started.append(Command(*args, cwd=tmp_path))
        return started[-1]

    try:
        service = run("serve", "--port", port)
        service.expect("Press Ctrl")
        while True:
            with socket.socket() as probe:
                if probe.connect_ex(("127.0.0.1", int(port))) == 0:
                    break
        sender = run("send", "big.bin", *common)
        receiver = run("receive", sender.expect(r"Room code: (\d{3}-\d{3})"), *common)
        for c in (sender, receiver):
            c.expect(r"same code\?")
        for c in (sender, receiver):
            c.answer("y\n")
        receiver.expect(r"[1-9]\d*\.\d / 4096\.0 MiB")
        assert re.search(r"\.part$", "\n".join(os.listdir(tmp_path / "received")))
        if victim == "service":
            os.kill(service.process.pid, signal.SIGKILL)
        else:
            stopped = sender if victim == "sender" else receiver
            os.kill(stopped.process.pid, signal.SIGINT)
        assert [sender.finish(), receiver.finish()] == exit_codes, sender.text + receiver.text
        assert "Traceback" not in sender.text + receiver.text
        assert os.listdir(tmp_path / "received") == []
    finally:
        for c in started:
            c.stop()
