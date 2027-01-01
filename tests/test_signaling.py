"""Rendezvous: one valid pair per room, bounded state, strict messages."""

from __future__ import annotations

import asyncio
import datetime
import ipaddress
import json
import socket
import ssl
from pathlib import Path
from types import SimpleNamespace

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
from websockets.asyncio.client import connect
from websockets.asyncio.server import serve
from websockets.datastructures import Headers
from websockets.exceptions import InvalidStatus

from pyvault import relay as relay_module
from pyvault import signaling_server as server_module
from pyvault.config import ServerLimits
from pyvault.exceptions import ConnectivityError, SignalingError, UsageError
from pyvault.signaling_client import PairInfo, SignalingClient, proxy_setting
from pyvault.signaling_server import (
    MAX_WRITE_BUFFER,
    RateLimiter,
    check_candidates,
    client_address,
    dumps,
    format_room_code,
    new_room_code,
    normalize_room_code,
    rate_key,
    start_server,
)
from pyvault.transport import RelayTransport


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


async def test_one_address_cannot_take_every_connection(make_server) -> None:
    """The address comes from the tunnel header here, since every test client is on loopback."""
    limits = ServerLimits(max_connections=8, max_connections_per_address=2)
    srv = await make_server(limits, client_ip_header="CF-Connecting-IP")
    one, two = ({"CF-Connecting-IP": ip} for ip in ("203.0.113.1", "203.0.113.2"))
    url = srv.url + "/signal"
    async with connect(url, additional_headers=one), connect(url, additional_headers=one):
        async with connect(url, additional_headers=one) as third:
            assert json.loads(await third.recv())["code"] == "server_busy"
        async with connect(url, additional_headers=two) as other:
            await other.send(dumps("register", caps=["relay"]))
            assert json.loads(await other.recv())["type"] == "registered"


async def test_silent_sockets_do_not_keep_honest_clients_out(make_server) -> None:
    """Sockets that never send a request used to be counted nowhere."""
    srv = await make_server(ServerLimits(max_pending_handshakes=8))
    port = int(srv.url.rsplit(":", 1)[1])
    silent = [await asyncio.open_connection("127.0.0.1", port) for _ in range(60)]
    try:
        async with SignalingClient(srv.url) as s:
            assert len(await s.register(["relay"], [])) == 6
            await asyncio.sleep(0.1)
            still_open = sum(not reader.at_eof() for reader, _ in silent)
            assert still_open <= 8
    finally:
        for _, writer in silent:
            writer.close()


async def test_a_visitor_behind_the_tunnel_has_an_own_rate_limit(make_server) -> None:
    async def join(srv, address: str) -> str:
        headers = {"CF-Connecting-IP": address}
        async with connect(srv.url + "/signal", additional_headers=headers) as ws:
            await ws.send(dumps("join", room="000000", caps=["relay"]))
            return str(json.loads(await ws.recv())["code"])

    limits = ServerLimits(max_join_per_window=1)
    srv = await make_server(limits, client_ip_header="CF-Connecting-IP")
    assert await join(srv, "203.0.113.1") == "room_unavailable"
    assert await join(srv, "203.0.113.1") == "rate_limited"
    assert await join(srv, "203.0.113.2") == "room_unavailable"  # somebody else is not affected
    plain = await make_server(limits)  # without the option the header means nothing
    assert await join(plain, "203.0.113.1") == "room_unavailable"
    assert await join(plain, "203.0.113.2") == "rate_limited"


@pytest.mark.parametrize(
    ("remote", "values", "expected"),
    [
        ("127.0.0.1", ["203.0.113.9"], "203.0.113.9"),
        ("::1", ["2001:db8::1"], "2001:db8::1"),
        ("198.51.100.7", ["203.0.113.9"], "198.51.100.7"),  # not from the tunnel: a lie
        ("127.0.0.1", ["203.0.113.9", "203.0.113.8"], "127.0.0.1"),
        ("127.0.0.1", ["not an address"], "127.0.0.1"),
        ("127.0.0.1", [], "127.0.0.1"),
    ],
)
def test_the_address_header_counts_only_from_this_computer(remote, values, expected) -> None:
    headers = Headers([("CF-Connecting-IP", v) for v in values])
    conn = SimpleNamespace(remote_address=(remote, 1), request=SimpleNamespace(headers=headers))
    assert client_address(conn, "CF-Connecting-IP") == expected


# ---------------------------------------------------------------- clients that do not read


async def _raw_websocket(port: int, path: str) -> socket.socket:
    """A WebSocket opened by hand, so that nothing reads what the server answers."""
    loop = asyncio.get_running_loop()
    raw = socket.socket()
    raw.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4096)
    raw.setblocking(False)
    await loop.sock_connect(raw, ("127.0.0.1", port))
    request = (
        f"GET {path} HTTP/1.1\r\nHost: x\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
        "Sec-WebSocket-Key: AAAAAAAAAAAAAAAAAAAAAA==\r\nSec-WebSocket-Version: 13\r\n\r\n"
    )
    await loop.sock_sendall(raw, request.encode())
    assert b" 101 " in await loop.sock_recv(raw, 4096)
    return raw


def _ping(size: int) -> bytes:
    return bytes([0x89, 0x80 | size]) + bytes(4 + size)


@pytest.mark.parametrize("path", ["/signal", "/relay"])
@pytest.mark.parametrize("size", [0, 125])
async def test_ping_flood_cannot_grow_the_write_buffer(path: str, size: int) -> None:
    server, _, _ = await start_server("127.0.0.1", 0)
    loop = asyncio.get_running_loop()
    raw = await _raw_websocket(server.sockets[0].getsockname()[1], path)
    try:
        (conn,) = server.connections
        conn.transport.get_extra_info("socket").setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 1)
        blob, largest = _ping(size) * (65_536 // (6 + size)), 0
        async with asyncio.timeout(8):
            with pytest.raises(OSError):  # the server cuts the connection
                while True:
                    await loop.sock_sendall(raw, blob)
                    await asyncio.sleep(0)
                    largest = max(largest, conn.transport.get_write_buffer_size())
        assert largest <= MAX_WRITE_BUFFER
    finally:
        raw.close()
        server.close()
        await server.wait_closed()


async def test_stalled_client_below_the_buffer_limit_is_dropped(monkeypatch) -> None:
    """Its error message cannot be sent, and waiting for that must have a deadline."""
    monkeypatch.setattr(server_module, "FIRST_MESSAGE_TIMEOUT_S", 0.5)
    monkeypatch.setattr(relay_module, "CLOSE_TIMEOUT_S", 0.2)
    monkeypatch.setattr(server_module, "CLOSE_TIMEOUT_S", 0.2, raising=False)
    server, _, _ = await start_server("127.0.0.1", 0)
    raw = await _raw_websocket(server.sockets[0].getsockname()[1], "/signal")
    try:
        (conn,) = server.connections
        conn.transport.get_extra_info("socket").setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 1)
        while not conn.paused:
            await asyncio.get_running_loop().sock_sendall(raw, _ping(125) * 20)
            await asyncio.sleep(0)
        assert conn.transport.get_write_buffer_size() < MAX_WRITE_BUFFER
        async with asyncio.timeout(3):
            await conn.wait_closed()
    finally:
        raw.close()
        server.close()
        await server.wait_closed()


# ---------------------------------------------------------------- relay slots of dead pairings


@pytest.mark.parametrize("chosen", [None, "relay"])
async def test_relay_slot_is_released_when_the_pair_leaves(live, chosen: str | None) -> None:
    async with SignalingClient(live.url) as s, SignalingClient(live.url) as r:
        await r.join(await s.register(["relay"], []), ["relay"])
        await s.wait_paired()
        assert live.relay.active_sessions == 1
        if chosen:
            await r.send_path(chosen)
            await s.wait_path(2)
    for _ in range(100):
        if not live.relay.active_sessions:
            break
        await asyncio.sleep(0.01)
    assert live.relay.active_sessions == live.relay.outstanding_tokens == 0


# ---------------------------------------------------------------- admission


async def test_join_rate_limit(make_server) -> None:
    srv = await make_server(ServerLimits(max_join_per_window=2))
    for expected in ("room_unavailable", "room_unavailable", "rate_limited"):
        async with SignalingClient(srv.url) as r:
            with pytest.raises(SignalingError, match=expected):
                await r.join("000000", ["relay"])


async def test_wrong_secrets_are_counted_apart_from_honest_clients(make_server) -> None:
    limits = ServerLimits(max_access_failures_per_window=2, max_register_per_window=1)
    srv = await make_server(limits, secret="correct horse battery staple")
    for expected in ("access_denied", "access_denied", "rate_limited", "rate_limited"):
        async with SignalingClient(srv.url, access="wrong") as s:
            with pytest.raises(SignalingError, match=expected):
                await s.register(["relay"], [])
    # Same address (as behind a tunnel): the failures of others cost an honest client nothing.
    async with SignalingClient(srv.url, access="correct horse battery staple") as s:
        assert len(await s.register(["relay"], [])) == 6


def test_rate_key_groups_ipv6_by_64() -> None:
    assert rate_key("2001:db8:1:2::1") == rate_key("2001:db8:1:2:ffff::9")
    assert rate_key("2001:db8:1:2::1") != rate_key("2001:db8:1:3::1")
    assert rate_key("::1") != rate_key("0.0.0.1")
    assert rate_key("::ffff:192.0.2.1") == rate_key("192.0.2.1") == "192.0.2.1"
    assert rate_key("192.0.2.1") != rate_key("192.0.2.2")
    assert rate_key("fe80::1%eth0") == rate_key("fe80::2")
    assert rate_key("?") == "?"


@pytest.mark.parametrize("path", ["/signal", "/relay"])
async def test_browser_origin_is_refused(live, path: str) -> None:
    with pytest.raises(InvalidStatus) as caught:
        async with connect(live.url + path, origin="https://evil.example"):
            pass
    assert caught.value.response.status_code == 403


def test_ipv6_loopback_candidate_is_valid() -> None:
    cand = [{"host": "::1", "port": 5000}]
    assert check_candidates(cand) == cand


# ---------------------------------------------------------------- untrusted server


async def _against(reply: str, action):
    """Run ``action(client)`` against a hostile server that answers everything with ``reply``."""

    async def hostile(ws) -> None:
        async for _ in ws:
            await ws.send(reply)

    async with serve(hostile, "127.0.0.1", 0, compression=None) as server:
        port = server.sockets[0].getsockname()[1]
        async with SignalingClient(f"ws://127.0.0.1:{port}") as sig:
            return await action(sig)


@pytest.mark.parametrize(
    "code", ["\x1b[2J", "a\x07", "busy\n", "a\u202eb", "x" * 41, "", "CAPS", 7, None, {"a": 1}]
)
async def test_untrusted_error_code_is_not_shown(code: object) -> None:
    reply = json.dumps({"v": 1, "type": "error", "code": code})
    with pytest.raises(SignalingError) as caught:
        await _against(reply, lambda sig: sig.register(["relay"], []))
    assert str(caught.value) == "rendezvous refused: unknown"


@pytest.mark.parametrize(
    "room", ["\x1b[31m1", "12345\n", "12345", "７３９４１２", "abcdef", 123456]
)
async def test_untrusted_room_code_is_refused(room: object) -> None:
    reply = json.dumps({"v": 1, "type": "registered", "room": room, "expires_in": 1})
    with pytest.raises(SignalingError, match="unexpected rendezvous reply"):
        await _against(reply, lambda sig: sig.register(["relay"], []))


@pytest.mark.parametrize("candidates", ["[1]", "[null]", '["x"]', "[[]]", "{}"])
async def test_malformed_candidates_are_a_clean_error(candidates: str) -> None:
    reply = (
        '{"v":1,"type":"paired","peer_caps":["direct"],"relay_token":null,"candidates":'
        + candidates
        + "}"
    )
    with pytest.raises(SignalingError, match="malformed pairing message"):
        await _against(reply, lambda sig: sig.join("123456", ["direct"]))


def test_repr_does_not_show_the_relay_token() -> None:
    assert "s3cret" not in repr(PairInfo(["relay"], "s3cret", []))


async def test_untrusted_certificate_is_refused(tmp_path: Path) -> None:
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "localhost")])
    now = datetime.datetime.now(datetime.UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(1)
        .not_valid_before(now - datetime.timedelta(days=1))
        .not_valid_after(now + datetime.timedelta(days=1))
        .add_extension(
            x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]), False
        )
        .sign(key, hashes.SHA256())
    )
    pem = tmp_path / "self-signed.pem"
    pem.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
        + cert.public_bytes(serialization.Encoding.PEM)
    )
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls.load_cert_chain(pem)
    reached = False

    async def handler(ws) -> None:
        nonlocal reached
        reached = True

    async with serve(handler, "127.0.0.1", 0, ssl=tls) as server:
        url = f"wss://127.0.0.1:{server.sockets[0].getsockname()[1]}"
        with pytest.raises(SignalingError, match="SSLCertVerificationError"):
            async with SignalingClient(url):
                pass
        with pytest.raises(ConnectivityError, match="SSLCertVerificationError"):
            await RelayTransport.open(url, "token")
    assert not reached
