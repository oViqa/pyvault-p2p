"""Path selection: direct, forced relay, fallback before handshake, candidate policy."""

from __future__ import annotations

import asyncio
import ipaddress

import pytest

from pyvault import transport as transport_module
from pyvault.diagnostics import probe_host, probe_join
from pyvault.exceptions import ConnectivityError, ProtocolError
from pyvault.handshake import run_handshake
from pyvault.protocol import MsgType, Role, protected_header
from pyvault.signaling_client import PairInfo, SignalingClient
from pyvault.transport import (
    DEFAULT_DIRECT_NETS,
    RelayTransport,
    TcpTransport,
    allowed_candidates,
    host_session,
    join_session,
    open_listener,
    permitted_networks,
    sender_establish,
)


async def _probe(
    url: str,
    mode_h: str,
    mode_j: str,
    advertise: str | None = None,
    nets: tuple[str, ...] = ("127.0.0.0/8",),
    frames: int = 4,
):
    loop = asyncio.get_running_loop()
    code: asyncio.Future[str] = loop.create_future()
    host = asyncio.create_task(
        probe_host(
            url, mode_h, frames, 4096, "127.0.0.1", advertise, None, lambda s: None, code.set_result
        )
    )
    join = asyncio.create_task(
        probe_join(url, await asyncio.wait_for(code, 5), mode_j, frames, nets, None, lambda s: None)
    )
    return await asyncio.wait_for(asyncio.gather(host, join), 20)


@pytest.mark.parametrize(
    "mode,expected", [("direct", "direct"), ("relay", "relay"), ("auto", "direct")]
)
async def test_probe_paths(live, mode: str, expected: str) -> None:
    h, j = await _probe(live.url, mode, mode)
    assert h.path == j.path == expected
    assert h.digest == j.digest
    await asyncio.sleep(0.05)
    assert live.relay.active_sessions == 0 and not live.rendezvous.rooms


async def test_auto_falls_back_to_relay_when_direct_unreachable(live) -> None:
    # Advertise an address nobody listens on (listener is bound to 127.0.0.1 only).
    h, j = await _probe(live.url, "auto", "auto", advertise="127.0.0.2")
    assert h.path == j.path == "relay"


async def test_candidate_outside_allowed_networks_is_not_probed(live) -> None:
    h, j = await _probe(live.url, "auto", "auto", nets=("10.0.0.0/8",))
    assert h.path == "relay"


async def test_direct_only_fails_without_fallback(live) -> None:
    with pytest.raises(ConnectivityError):
        await _probe(live.url, "direct", "direct", advertise="127.0.0.2")


def test_allowed_candidates_policy() -> None:
    nets = [ipaddress.ip_network("192.168.1.0/24")]
    cands = [
        {"host": "192.168.1.20", "port": 5000},
        {"host": "192.168.2.20", "port": 5000},
        {"host": "127.0.0.1", "port": 5000},
        {"host": "8.8.8.8", "port": 53},
        {"host": "host.example", "port": 1},
        {"host": "192.168.1.21", "port": 70000},
    ]
    assert allowed_candidates(cands, nets) == [("192.168.1.20", 5000)]


async def test_peer_that_stops_reading_cannot_block_send_or_close(monkeypatch) -> None:
    monkeypatch.setattr(transport_module, "FRAME_SEND_TIMEOUT_S", 0.3)
    monkeypatch.setattr(transport_module, "CLOSE_TIMEOUT_S", 0.3)
    listener = await open_listener("127.0.0.1")
    _, stalled = await asyncio.open_connection("127.0.0.1", listener.port)
    sender = TcpTransport(*await listener.accepted)
    body = protected_header(MsgType.DATA_CHUNK, 0) + bytes(65_536 + 16)
    async with asyncio.timeout(10):
        with pytest.raises(ProtocolError, match="send timed out"):
            while True:
                await sender.send_frame(body)
        await sender.close()
    stalled.transport.abort()
    await listener.close()


# ---------------------------------------------------------------- the server cannot choose for us


class _PathIs:
    def __init__(self, path: str) -> None:
        self.path = path

    async def wait_path(self, _: float) -> str:
        return self.path


async def test_direct_only_sender_refuses_a_relay_path(live) -> None:
    listener = await open_listener("127.0.0.1")
    pair = PairInfo(["direct"], "token-from-a-lying-server", [])
    with pytest.raises(ConnectivityError, match="relay mode is off"):
        await sender_establish(_PathIs("relay"), pair, listener, live.url, mode="direct")
    assert not listener.server.is_serving()


def test_loopback_is_only_a_default_for_a_local_server() -> None:
    local = [{"host": "127.0.0.1", "port": 5000}, {"host": "::1", "port": 5000}]
    both = [("127.0.0.1", 5000), ("::1", 5000)]

    def allowed(server: str, nets: tuple[str, ...]) -> list[tuple[str, int]]:
        return allowed_candidates(local, permitted_networks(server, nets))

    for server in ("ws://127.0.0.1:8765", "ws://localhost:8765", "ws://[::1]:8765"):
        assert allowed(server, DEFAULT_DIRECT_NETS) == both
    assert allowed("wss://demo.example", DEFAULT_DIRECT_NETS) == []
    assert allowed("wss://demo.example", ("127.0.0.0/8",)) == both[:1]  # the user asked for it


# ---------------------------------------------------------------- nothing is left open


@pytest.mark.parametrize("side", ["host", "join"])
@pytest.mark.parametrize("mode", ["direct", "relay"])
async def test_cancelled_leave_closes_the_transport(live, monkeypatch, side: str, mode) -> None:
    leaving = asyncio.Event()
    closed: list[object] = []

    async def stuck(self: SignalingClient) -> None:
        leaving.set()
        await asyncio.sleep(60)

    for cls in (TcpTransport, RelayTransport):

        async def close(self, real=cls.close) -> None:
            closed.append(self)
            await real(self)

        monkeypatch.setattr(cls, "close", close)
    monkeypatch.setattr(SignalingClient, "leave", stuck)
    room: asyncio.Future[str] = asyncio.get_running_loop().create_future()
    quiet = lambda _: None  # noqa: E731
    host = asyncio.create_task(
        host_session(live.url, mode, "127.0.0.1", None, None, quiet, room.set_result)
    )
    join = asyncio.create_task(
        join_session(live.url, await room, mode, ["127.0.0.0/8"], None, quiet)
    )
    await asyncio.wait_for(leaving.wait(), 3)
    await asyncio.sleep(0.1)  # both sides are now in leave()
    first, second = (host, join) if side == "host" else (join, host)
    first.cancel()
    await asyncio.wait({first}, timeout=3)
    assert first.cancelled() and len(closed) == 1
    second.cancel()
    await asyncio.wait({second}, timeout=3)
    assert len(closed) == 2


async def test_no_relay_connection_after_a_failed_direct_handshake(live, monkeypatch) -> None:
    opened: list[str] = []

    async def record(server: str, token: str, wait: float = 0) -> None:
        opened.append(server)
        raise ConnectivityError("not expected")

    monkeypatch.setattr(RelayTransport, "open", record)
    room: asyncio.Future[str] = asyncio.get_running_loop().create_future()
    quiet = lambda _: None  # noqa: E731
    host = asyncio.create_task(
        host_session(live.url, "auto", "127.0.0.1", None, None, quiet, room.set_result)
    )
    b = await join_session(live.url, await room, "auto", ["127.0.0.0/8"], None, quiet)
    a = await host
    assert a.kind == b.kind == "direct"
    await b.send_frame(protected_header(MsgType.DATA_CHUNK, 0) + bytes(17))  # not a handshake
    with pytest.raises(ProtocolError):
        await run_handshake(a, Role.SENDER)
    await b.close()
    assert opened == [] and live.relay.active_sessions == live.relay.outstanding_tokens == 0
