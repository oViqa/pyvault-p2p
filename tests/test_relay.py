"""Relay: joins exactly two authorized legs, forwards frames, cleans up."""

from __future__ import annotations

import asyncio
import json

import pytest
from websockets.asyncio.client import connect

from pyvault.config import ServerLimits
from pyvault.exceptions import ConnectivityError, ProtocolError
from pyvault.protocol import MsgType, encode_frame, protected_header
from pyvault.transport import RelayTransport


def body(n: int, seq: int = 0) -> bytes:
    return protected_header(MsgType.DATA_CHUNK, seq) + b"\xab" * n + bytes(16)


async def _pair(srv) -> tuple[RelayTransport, RelayTransport]:
    tokens = srv.relay.issue_pair()
    assert tokens
    return await asyncio.gather(
        RelayTransport.open(srv.url, tokens[0]), RelayTransport.open(srv.url, tokens[1])
    )


async def test_forwards_both_directions(live) -> None:
    a, b = await _pair(live)
    await a.send_frame(body(100))
    assert await b.receive_frame(2) == body(100)
    await b.send_frame(body(5, 1))
    assert await a.receive_frame(2) == body(5, 1)
    await a.close()
    with pytest.raises(ProtocolError):  # either leg leaving closes both
        await b.receive_frame(2)
    await asyncio.sleep(0.05)
    assert live.relay.active_sessions == 0


async def test_unknown_token_rejected(live) -> None:
    with pytest.raises(ConnectivityError):
        await RelayTransport.open(live.url, "not-a-token")


async def test_token_single_use(live) -> None:
    s_tok, r_tok = live.relay.issue_pair()
    a, b = await asyncio.gather(
        RelayTransport.open(live.url, s_tok), RelayTransport.open(live.url, r_tok)
    )
    with pytest.raises(ConnectivityError):
        await RelayTransport.open(live.url, s_tok)
    await a.close()
    await b.close()


async def test_peer_absent_times_out(make_server) -> None:
    srv = await make_server(ServerLimits(relay_token_lifetime_s=0.3))
    s_tok, _ = srv.relay.issue_pair()
    with pytest.raises(ConnectivityError):
        await RelayTransport.open(srv.url, s_tok, wait=2)


async def test_text_after_admission_closes_both(live) -> None:
    s_tok, r_tok = live.relay.issue_pair()
    b_task = asyncio.create_task(RelayTransport.open(live.url, r_tok))
    async with connect(live.url + "/relay", compression=None) as ws:
        await ws.send(json.dumps({"v": 1, "type": "relay_auth", "token": s_tok}))
        assert json.loads(await ws.recv())["type"] == "relay_ready"
        b = await b_task
        await ws.send("sneaky text")
        with pytest.raises(ProtocolError):
            await b.receive_frame(2)


async def test_malformed_binary_closes_both(live) -> None:
    s_tok, r_tok = live.relay.issue_pair()
    b_task = asyncio.create_task(RelayTransport.open(live.url, r_tok))
    async with connect(live.url + "/relay", compression=None) as ws:
        await ws.send(json.dumps({"v": 1, "type": "relay_auth", "token": s_tok}))
        await ws.recv()
        b = await b_task
        frame = encode_frame(body(10))
        await ws.send(frame[:-1])  # length prefix no longer matches
        with pytest.raises(ProtocolError):
            await b.receive_frame(2)


async def test_byte_cap(make_server) -> None:
    srv = await make_server(ServerLimits(relay_byte_cap=200_000))
    a, b = await _pair(srv)
    with pytest.raises(ProtocolError):
        for i in range(10):
            await a.send_frame(body(65_536, i))
            await b.receive_frame(2)


async def test_idle_timeout(make_server) -> None:
    srv = await make_server(ServerLimits(relay_idle_timeout_s=0.3))
    a, b = await _pair(srv)
    with pytest.raises(ProtocolError):
        await b.receive_frame(3)


async def test_session_capacity(make_server) -> None:
    srv = await make_server(ServerLimits(max_relay_sessions=1))
    assert srv.relay.issue_pair() is not None
    assert srv.relay.issue_pair() is None
