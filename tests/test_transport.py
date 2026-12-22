"""Path selection: direct, forced relay, fallback before handshake, candidate policy."""

from __future__ import annotations

import asyncio
import ipaddress

import pytest

from pyvault import transport as transport_module
from pyvault.diagnostics import probe_host, probe_join
from pyvault.exceptions import ConnectivityError, ProtocolError
from pyvault.protocol import MsgType, protected_header
from pyvault.transport import TcpTransport, allowed_candidates, open_listener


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
