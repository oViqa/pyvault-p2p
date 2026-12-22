"""Rendezvous: one valid pair per room, bounded state, strict messages."""

from __future__ import annotations

import asyncio
import json

import pytest
from websockets.asyncio.client import connect

from pyvault.config import ServerLimits
from pyvault.exceptions import SignalingError, UsageError
from pyvault.signaling_client import SignalingClient, proxy_setting
from pyvault.signaling_server import (
    RateLimiter,
    format_room_code,
    new_room_code,
    normalize_room_code,
)


def test_room_code_format() -> None:
    codes = {new_room_code() for _ in range(2000)}
    assert all(len(c) == 6 and c.isdigit() for c in codes)
    assert any(c.startswith("0") for c in codes)  # leading zeroes preserved (p ~ 1 - 0.9^2000)
    assert format_room_code("039412") == "039-412"
    for ok in ("739412", "739-412", " 739 412 "):
        assert normalize_room_code(ok) == "739412"
    for bad in ("73941", "7394123", "abc-def", "７３９４１２", "739_412"):
        with pytest.raises(ValueError):
            normalize_room_code(bad)


def test_rate_limiter_window_and_bounded_table() -> None:
    now = [0.0]
    rl = RateLimiter(limit=2, window=10, max_entries=3, clock=lambda: now[0])
    assert rl.allow("a") and rl.allow("a") and not rl.allow("a")
    now[0] = 10.0
    assert rl.allow("a")
    for k in "bcdef":
        rl.allow(k)
    assert len(rl) == 3  # never more than max_entries addresses tracked


async def test_pairing_consumes_room(live) -> None:
    async with SignalingClient(live.url) as s, SignalingClient(live.url) as r:
        code = await s.register(["relay"], [])
        assert code in live.rendezvous.rooms
        pair_r = await r.join(format_room_code(code), ["relay"])
        pair_s = await s.wait_paired()
        assert pair_r.relay_token and pair_s.relay_token
        assert pair_r.relay_token != pair_s.relay_token  # distinct per role
        assert code not in live.rendezvous.rooms  # consumed immediately
        async with SignalingClient(live.url) as third:
            with pytest.raises(SignalingError, match="room_unavailable"):
                await third.join(code, ["relay"])


async def test_unknown_room_gives_generic_error(live) -> None:
    async with SignalingClient(live.url) as r:
        with pytest.raises(SignalingError, match="room_unavailable"):
            await r.join("000000" if "000000" not in live.rendezvous.rooms else "000001", ["relay"])


async def test_two_simultaneous_joiners_exactly_one_wins(live) -> None:
    async with SignalingClient(live.url) as s:
        code = await s.register(["relay"], [])
        a, b = SignalingClient(live.url), SignalingClient(live.url)
        async with a, b:
            results = await asyncio.gather(
                a.join(code, ["relay"]), b.join(code, ["relay"]), return_exceptions=True
            )
        assert sum(isinstance(x, SignalingError) for x in results) == 1


async def test_room_expires(make_server) -> None:
    srv = await make_server(ServerLimits(room_lifetime_s=0.2))
    async with SignalingClient(srv.url) as s:
        code = await s.register(["relay"], [])
        with pytest.raises(SignalingError, match="expired"):
            await s.wait_paired(timeout=2)
    await asyncio.sleep(0.05)
    assert code not in srv.rendezvous.rooms


async def test_sender_disconnect_releases_room(live) -> None:
    async with SignalingClient(live.url) as s:
        await s.register(["relay"], [])
    for _ in range(50):
        if not live.rendezvous.rooms:
            break
        await asyncio.sleep(0.01)
    assert not live.rendezvous.rooms


async def test_register_rate_limit(make_server) -> None:
    srv = await make_server(ServerLimits(max_register_per_window=2))
    clients = [SignalingClient(srv.url) for _ in range(3)]
    for c in clients:
        await c.__aenter__()
    try:
        await clients[0].register(["relay"], [])
        await clients[1].register(["relay"], [])
        with pytest.raises(SignalingError, match="rate_limited"):
            await clients[2].register(["relay"], [])
    finally:
        for c in clients:
            await c.__aexit__(None, None, None)


async def test_room_cap(make_server) -> None:
    srv = await make_server(ServerLimits(max_rooms=1))
    async with SignalingClient(srv.url) as a, SignalingClient(srv.url) as b:
        await a.register(["relay"], [])
        with pytest.raises(SignalingError, match="server_busy"):
            await b.register(["relay"], [])


async def _raw_exchange(url: str, payload: str | bytes) -> dict:
    async with connect(url + "/signal", compression=None) as ws:
        await ws.send(payload)
        return json.loads(await ws.recv())


@pytest.mark.parametrize(
    "payload,code",
    [
        ('{"v":2,"type":"register","caps":["relay"]}', "unsupported_version"),
        ('{"v":true,"type":"register","caps":["relay"]}', "unsupported_version"),
        ('{"v":1,"type":"hello"}', "unexpected_type"),
        ('{"v":1,"type":"register","caps":["relay"],"extra":1}', "bad_message"),
        ('{"v":1,"type":"register","caps":["relay"],"caps":["direct"]}', "bad_message"),
        ('{"v":1,"type":"register","caps":["teleport"]}', "bad_message"),
        ('{"v":1,"type":"register","caps":["relay","relay"]}', "bad_message"),
        ('{"v":1,"type":"join","room":123456,"caps":["relay"]}', "bad_message"),
        ("[1,2,3]", "bad_message"),
        ("not json", "bad_message"),
        (b"\x00binary", "bad_message"),
    ],
)
async def test_malformed_messages_rejected(live, payload: str | bytes, code: str) -> None:
    reply = await _raw_exchange(live.url, payload)
    assert reply == {"v": 1, "type": "error", "code": code}


@pytest.mark.parametrize(
    "cand",
    [
        {"host": "0.0.0.0", "port": 1},
        {"host": "224.0.0.1", "port": 1},
        {"host": "255.255.255.255", "port": 1},
        {"host": "example.com", "port": 1},
        {"host": "10.0.0.1", "port": 0},
        {"host": "10.0.0.1", "port": True},
        {"host": "10.0.0.1", "port": 80, "x": 1},
    ],
)
async def test_bad_candidates_rejected(live, cand: dict) -> None:
    payload = json.dumps({"v": 1, "type": "register", "caps": ["direct"], "candidates": [cand]})
    assert (await _raw_exchange(live.url, payload))["code"] == "bad_message"


async def test_oversized_signal_message_closes(live) -> None:
    async with connect(live.url + "/signal", compression=None, max_size=None) as ws:
        await ws.send("x" * 5000)
        with pytest.raises(Exception):  # noqa: B017 - server closes with 1009 message too big
            await asyncio.wait_for(ws.recv(), 2)


async def test_access_secret_enforced(make_server) -> None:
    srv = await make_server(secret="correct horse battery staple")
    async with SignalingClient(srv.url, access="wrong") as s:
        with pytest.raises(SignalingError, match="access_denied"):
            await s.register(["relay"], [])
    async with SignalingClient(srv.url) as s:
        with pytest.raises(SignalingError, match="access_denied"):
            await s.register(["relay"], [])
    async with SignalingClient(srv.url, access="correct horse battery staple") as s:
        assert len(await s.register(["relay"], [])) == 6


async def test_access_with_lone_surrogate_is_denied_cleanly(make_server) -> None:
    srv = await make_server(secret="correct horse battery staple")
    payload = '{"v":1,"type":"register","caps":["relay"],"access":"\\ud800"}'
    assert (await _raw_exchange(srv.url, payload))["code"] == "access_denied"


@pytest.mark.parametrize("url", ["ws://192.168.1.20:8765", "ws://127.0.0.1:80@evil.example"])
def test_access_secret_never_sent_in_cleartext(url: str) -> None:
    with pytest.raises(UsageError) as info:
        SignalingClient(url, access="correct horse battery staple")
    assert "staple" not in str(info.value)
    SignalingClient(url)  # fine without a secret
    assert proxy_setting(url) is True


@pytest.mark.parametrize("url", ["wss://x.example", "ws://127.0.0.1:1", "ws://[::1]:1"])
def test_access_secret_allowed_over_tls_or_loopback(url: str) -> None:
    assert SignalingClient(url, access="correct horse battery staple").access


async def test_connection_cap_covers_unauthenticated_clients(make_server) -> None:
    srv = await make_server(ServerLimits(max_connections=2))
    async with connect(srv.url + "/relay"), connect(srv.url + "/signal"):
        async with connect(srv.url + "/relay") as third:
            assert json.loads(await third.recv())["code"] == "server_busy"
    await asyncio.sleep(0.05)
    async with SignalingClient(srv.url) as s:  # slots are released
        assert len(await s.register(["relay"], [])) == 6
