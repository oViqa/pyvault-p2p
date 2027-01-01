"""Relay: joins exactly two authorized legs, forwards frames, cleans up."""

from __future__ import annotations

import asyncio
import json

import pytest
from websockets.asyncio.client import connect
from websockets.asyncio.server import serve

from pyvault import relay as relay_module
from pyvault.config import ServerLimits
from pyvault.exceptions import ConnectionLostError, ConnectivityError, ExitCode, ProtocolError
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


# ---------------------------------------------------------------- bounded sessions


async def _until_no_session(srv) -> None:
    for _ in range(200):
        if not srv.relay.active_sessions:
            return
        await asyncio.sleep(0.02)
    raise AssertionError("the relay slot is still taken")


async def test_flood_from_both_ends_without_reading_frees_the_slot(
    make_server, monkeypatch
) -> None:
    """Both relay directions are then blocked in send(), where no recv() timeout applies."""
    monkeypatch.setattr(relay_module, "CLOSE_TIMEOUT_S", 0.2)
    srv = await make_server(ServerLimits(relay_idle_timeout_s=0.4))
    a, b = await _pair(srv)

    async def flood(t: RelayTransport) -> None:
        while True:
            await t.send_frame(body(65_536))

    floods = [asyncio.create_task(flood(t)) for t in (a, b)]
    try:
        await _until_no_session(srv)
    finally:
        for f in floods:
            f.cancel()
        await asyncio.gather(*floods, return_exceptions=True)
        await asyncio.gather(a.close(), b.close())


async def test_dripped_frames_cannot_outlive_the_session_lifetime(make_server) -> None:
    srv = await make_server(ServerLimits(relay_session_lifetime_s=0.4))
    a, b = await _pair(srv)

    async def drip() -> None:
        while True:
            await a.send_frame(body(1))
            await asyncio.sleep(0.05)

    async with asyncio.timeout(4):
        with pytest.raises(ConnectionLostError):
            await asyncio.gather(drip(), _read_all(b))
    await _until_no_session(srv)
    await asyncio.gather(a.close(), b.close())


async def _read_all(t: RelayTransport) -> None:
    while True:
        await t.receive_frame(2)


# ---------------------------------------------------------------- how a session ends


@pytest.mark.parametrize(
    ("limits", "code"),
    [
        (ServerLimits(relay_idle_timeout_s=0.2), "idle_timeout"),
        (ServerLimits(relay_session_lifetime_s=0.2), "session_expired"),
        (ServerLimits(relay_byte_cap=10), "byte_cap"),
    ],
)
async def test_relay_limit_is_a_lost_connection_not_an_attack(make_server, limits, code) -> None:
    srv = await make_server(limits)
    a, b = await _pair(srv)
    if code == "byte_cap":
        await a.send_frame(body(100))
    for leg in (a, b):  # both sides are told
        with pytest.raises(ConnectionLostError, match=code) as caught:
            await leg.receive_frame(2)
        assert caught.value.exit_code is ExitCode.CONNECTIVITY
        assert not isinstance(caught.value, ConnectivityError)  # that family may cause a fallback
    await asyncio.gather(a.close(), b.close())


async def _open_against(replies: list[str]) -> RelayTransport:
    """Open a relay leg against a hostile relay that sends ``replies`` after the auth."""

    async def hostile(ws) -> None:
        await ws.recv()
        for reply in replies:
            await ws.send(reply)
        await ws.wait_closed()

    async with serve(hostile, "127.0.0.1", 0, compression=None) as server:
        port = server.sockets[0].getsockname()[1]
        t = await RelayTransport.open(f"ws://127.0.0.1:{port}", "t", wait=2)
        try:
            await t.receive_frame(2)
        finally:
            await t.close()
    return t


READY = '{"v":1,"type":"relay_ready"}'
BAD_CODES = ["\x1b[2J", "a\x07", "idle\n", "a\u202eb", "x" * 41, "", 7, None, ["idle"]]


@pytest.mark.parametrize(
    "text",
    [
        "hello",
        "[" * 30_000,
        READY,
        '{"v":2,"type":"error","code":"idle_timeout"}',
        '{"v":1,"type":"error"}',
        *[json.dumps({"v": 1, "type": "error", "code": c}) for c in BAD_CODES],
    ],
)
async def test_other_text_from_the_relay_is_a_protocol_error(text: str) -> None:
    with pytest.raises(ProtocolError) as caught:
        await _open_against([READY, text])
    assert caught.value.exit_code is ExitCode.AUTHENTICATION
    assert str(caught.value) == "unexpected text message on relay"


@pytest.mark.parametrize("code", BAD_CODES)
async def test_untrusted_relay_code_is_not_shown(code: object) -> None:
    with pytest.raises(ConnectivityError) as caught:
        await _open_against([json.dumps({"v": 1, "type": "error", "code": code})])
    assert str(caught.value) == "relay refused: unknown"


async def test_deeply_nested_relay_reply_is_a_clean_error() -> None:
    with pytest.raises(ConnectivityError):
        await _open_against(["[" * 30_000])


async def test_cancelled_open_closes_the_socket() -> None:
    gone = asyncio.Event()
    authenticated = asyncio.Event()

    async def silent(ws) -> None:
        await ws.recv()
        authenticated.set()
        await ws.wait_closed()
        gone.set()

    async with serve(silent, "127.0.0.1", 0, compression=None) as server:
        port = server.sockets[0].getsockname()[1]
        opening = asyncio.create_task(RelayTransport.open(f"ws://127.0.0.1:{port}", "t"))
        await asyncio.wait_for(authenticated.wait(), 2)
        opening.cancel()
        with pytest.raises(asyncio.CancelledError):
            await opening
        await asyncio.wait_for(gone.wait(), 1)


# ---------------------------------------------------------------- token lifecycle


async def test_token_refused_after_expiry(make_server) -> None:
    srv = await make_server(ServerLimits(relay_token_lifetime_s=0.05))
    token, _ = srv.relay.issue_pair()
    await asyncio.sleep(0.1)
    with pytest.raises(ConnectivityError, match="bad_relay_message"):
        await RelayTransport.open(srv.url, token, wait=2)
    assert srv.relay.active_sessions == srv.relay.outstanding_tokens == 0


async def test_token_refused_after_revoke(live) -> None:
    tokens = live.relay.issue_pair()
    live.relay.revoke(tokens)
    assert live.relay.active_sessions == live.relay.outstanding_tokens == 0
    for token in tokens:
        with pytest.raises(ConnectivityError, match="bad_relay_message"):
            await RelayTransport.open(live.url, token, wait=2)


async def test_revoke_leaves_a_pair_with_a_connected_leg_alone(live) -> None:
    s_tok, r_tok = live.relay.issue_pair()
    first = asyncio.create_task(RelayTransport.open(live.url, s_tok))
    for _ in range(200):
        if live.relay.outstanding_tokens == 1:
            break
        await asyncio.sleep(0.01)
    live.relay.revoke((s_tok, r_tok))
    b = await RelayTransport.open(live.url, r_tok, wait=2)
    a = await first
    await a.send_frame(body(3))
    assert await b.receive_frame(2) == body(3)
    await asyncio.gather(a.close(), b.close())


async def test_a_lonely_leg_frees_its_slot(live) -> None:
    s_tok, r_tok = live.relay.issue_pair()
    async with connect(live.url + "/relay", compression=None) as ws:
        await ws.send(json.dumps({"v": 1, "type": "relay_auth", "token": s_tok}))
        async with asyncio.timeout(2):
            while live.relay.outstanding_tokens == 2:
                await asyncio.sleep(0.01)
    async with asyncio.timeout(2):
        while live.relay.active_sessions:
            await asyncio.sleep(0.01)
    with pytest.raises(ConnectivityError):  # nobody can join a session that is over
        await RelayTransport.open(live.url, r_tok)
