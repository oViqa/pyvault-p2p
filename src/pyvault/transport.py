"""Frame transports (direct TCP, WebSocket relay) and path selection.

Both transports carry the identical PyVault v2 frames, so the session layer cannot tell which
one is in use except through ``Transport.kind`` (shown to the user).

Fallback rule: relay fallback happens only for a *connectivity* failure while establishing
the direct path, i.e. before any handshake byte is exchanged. Once a transport is returned,
any later failure terminates the session.
"""

from __future__ import annotations

import asyncio
import contextlib
import ipaddress
import json
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Any, Literal, Protocol

from websockets.asyncio.client import ClientConnection, connect
from websockets.exceptions import ConnectionClosed, InvalidHandshake, InvalidURI

from .config import (
    CLOSE_TIMEOUT_S,
    DIRECT_CONNECT_TIMEOUT_S,
    FRAME_READ_TIMEOUT_S,
    FRAME_SEND_TIMEOUT_S,
    MAX_CANDIDATES,
    MAX_FRAME_SIZE,
    RELAY_MAX_QUEUE,
    RELAY_PATH,
    SIGNAL_VERSION,
)
from .exceptions import ConnectivityError, ProtocolError, UsageError
from .protocol import decode_frame, encode_frame, read_frame
from .signaling_client import PairInfo, SignalingClient, proxy_setting, ws_url

Mode = Literal["auto", "direct", "relay"]
Kind = Literal["direct", "relay"]
DEFAULT_DIRECT_NETS = ("127.0.0.0/8", "::1/128")


class Transport(Protocol):
    kind: Kind

    async def send_frame(self, body: bytes) -> None: ...
    async def receive_frame(self, timeout: float = FRAME_READ_TIMEOUT_S) -> bytes: ...
    async def close(self) -> None: ...


class TcpTransport:
    kind: Kind = "direct"

    def __init__(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        self.reader, self.writer = reader, writer
        self._wlock = asyncio.Lock()  # one serialized writer per direction

    async def send_frame(self, body: bytes) -> None:
        async with self._wlock:
            try:
                async with asyncio.timeout(FRAME_SEND_TIMEOUT_S):
                    self.writer.write(encode_frame(body))
                    await self.writer.drain()  # backpressure from a slow reader
            except TimeoutError as exc:
                raise ProtocolError("frame send timed out") from exc
            except (ConnectionError, OSError) as exc:
                raise ProtocolError("connection lost while sending") from exc

    async def receive_frame(self, timeout: float = FRAME_READ_TIMEOUT_S) -> bytes:
        try:
            return await read_frame(self.reader, timeout)
        except (ConnectionError, OSError) as exc:
            raise ProtocolError("connection lost while receiving") from exc

    async def close(self) -> None:
        self.writer.close()
        try:
            # wait_closed() waits for buffered data, so a peer that stops reading could block it.
            with contextlib.suppress(OSError):  # includes ConnectionError and TimeoutError
                async with asyncio.timeout(CLOSE_TIMEOUT_S):
                    await self.writer.wait_closed()
        finally:
            self.writer.transport.abort()  # no effect if already closed


class RelayTransport:
    kind: Kind = "relay"

    def __init__(self, ws: ClientConnection) -> None:
        self.ws = ws
        self._wlock = asyncio.Lock()

    @classmethod
    async def open(cls, server: str, token: str, wait: float = 65.0) -> RelayTransport:
        url = ws_url(server, RELAY_PATH)
        try:
            ws = await connect(
                url,
                compression=None,
                max_size=MAX_FRAME_SIZE,
                max_queue=RELAY_MAX_QUEUE,
                open_timeout=10,
                proxy=proxy_setting(url),
            )
        except (OSError, InvalidHandshake, InvalidURI, TimeoutError) as exc:
            raise ConnectivityError(f"cannot reach relay ({type(exc).__name__})") from exc
        try:
            await ws.send(json.dumps({"v": SIGNAL_VERSION, "type": "relay_auth", "token": token}))
            async with asyncio.timeout(wait):
                raw = await ws.recv()
            msg = json.loads(raw) if isinstance(raw, str) else None
            if not isinstance(msg, dict) or msg.get("type") != "relay_ready":
                code = msg.get("code") if isinstance(msg, dict) else None
                raise ConnectivityError(f"relay refused: {str(code)[:40]}")
        except (ConnectionClosed, TimeoutError, ValueError) as exc:
            await ws.close()
            raise ConnectivityError("relay did not pair both peers") from exc
        except ConnectivityError:
            await ws.close()
            raise
        return cls(ws)

    async def send_frame(self, body: bytes) -> None:
        async with self._wlock:
            try:
                async with asyncio.timeout(FRAME_SEND_TIMEOUT_S):
                    await self.ws.send(encode_frame(body))  # one full frame per binary message
            except TimeoutError as exc:
                raise ProtocolError("frame send timed out") from exc
            except ConnectionClosed as exc:
                raise ProtocolError("relay connection lost while sending") from exc

    async def receive_frame(self, timeout: float = FRAME_READ_TIMEOUT_S) -> bytes:
        try:
            async with asyncio.timeout(timeout):
                msg = await self.ws.recv()
        except TimeoutError as exc:
            raise ProtocolError("frame read timed out") from exc
        except ConnectionClosed as exc:
            raise ProtocolError("relay connection closed") from exc
        if isinstance(msg, str):
            raise ProtocolError("unexpected text message on relay")
        return decode_frame(msg)

    async def close(self) -> None:
        await self.ws.close()


# ---------------------------------------------------------------- candidate policy


def parse_networks(nets: Iterable[str]) -> list[ipaddress.IPv4Network | ipaddress.IPv6Network]:
    try:
        return [ipaddress.ip_network(n, strict=False) for n in nets]
    except ValueError as exc:
        raise UsageError(f"invalid network: {exc}") from exc


def allowed_candidates(
    cands: Sequence[dict[str, Any]],
    nets: Sequence[ipaddress.IPv4Network | ipaddress.IPv6Network],
) -> list[tuple[str, int]]:
    """Filter signaled candidates: numeric IPs only, inside explicitly allowed networks.

    The receiver never probes anything the user has not permitted; by default only loopback.
    """
    out: list[tuple[str, int]] = []
    for c in list(cands)[:MAX_CANDIDATES]:
        host, port = c.get("host"), c.get("port")
        if not isinstance(host, str) or type(port) is not int or not 1 <= port <= 65535:
            continue
        try:
            ip = ipaddress.ip_address(host)
        except ValueError:
            continue
        if ip.is_unspecified or ip.is_multicast or ip.is_reserved:
            continue
        if any(ip.version == n.version and ip in n for n in nets):
            out.append((str(ip), port))
    return out


# ---------------------------------------------------------------- path selection


@dataclass
class DirectListener:
    server: asyncio.Server
    accepted: asyncio.Future[tuple[asyncio.StreamReader, asyncio.StreamWriter]]
    host: str
    port: int

    async def close(self) -> None:
        # Stop listening only. Do not await wait_closed(): since Python 3.12 it also waits for
        # the accepted connection, which the session still uses.
        self.server.close()
        if not self.accepted.done():
            self.accepted.cancel()


async def open_listener(bind_host: str) -> DirectListener:
    """Bounded listener: accepts exactly one connection; later connections are closed."""
    loop = asyncio.get_running_loop()
    accepted: asyncio.Future[tuple[asyncio.StreamReader, asyncio.StreamWriter]] = (
        loop.create_future()
    )

    async def on_conn(r: asyncio.StreamReader, w: asyncio.StreamWriter) -> None:
        if accepted.done():
            w.close()
            return
        accepted.set_result((r, w))

    try:
        server = await asyncio.start_server(on_conn, bind_host, 0, backlog=1)
    except OSError as exc:
        raise UsageError(f"cannot listen on {bind_host}: {exc.strerror}") from exc
    port = server.sockets[0].getsockname()[1]
    return DirectListener(server, accepted, bind_host, port)


def sender_caps(mode: Mode) -> list[str]:
    return {"auto": ["direct", "relay"], "direct": ["direct"], "relay": ["relay"]}[mode]


async def sender_establish(
    sig: SignalingClient,
    pair: PairInfo,
    listener: DirectListener | None,
    server: str,
    timeout: float = DIRECT_CONNECT_TIMEOUT_S + 10,
) -> Transport:
    """Sender side: wait for the receiver's path decision, then complete that path only."""
    try:
        path = await sig.wait_path(timeout)
        if path == "direct":
            if listener is None:
                raise ConnectivityError("peer chose direct but direct mode is off")
            try:
                async with asyncio.timeout(DIRECT_CONNECT_TIMEOUT_S):
                    reader, writer = await listener.accepted
            except TimeoutError as exc:
                raise ConnectivityError("receiver did not connect directly") from exc
            return TcpTransport(reader, writer)
        if pair.relay_token is None:
            raise ConnectivityError("relay chosen but not available")
        if listener is not None:
            await listener.close()
            listener = None
        return await RelayTransport.open(server, pair.relay_token)
    finally:
        if listener is not None:
            await listener.close()  # close the unused listener in every outcome


async def receiver_establish(
    sig: SignalingClient,
    pair: PairInfo,
    mode: Mode,
    server: str,
    direct_nets: Sequence[ipaddress.IPv4Network | ipaddress.IPv6Network],
) -> Transport:
    """Receiver side: try permitted direct candidates for a bounded time, else the relay."""
    if mode in ("auto", "direct") and "direct" in pair.peer_caps:
        targets = allowed_candidates(pair.candidates, direct_nets)
        try:
            async with asyncio.timeout(DIRECT_CONNECT_TIMEOUT_S):
                for host, port in targets:
                    try:
                        reader, writer = await asyncio.open_connection(host, port)
                    except OSError:
                        continue
                    await sig.send_path("direct")
                    return TcpTransport(reader, writer)
        except TimeoutError:
            pass
        if mode == "direct":
            raise ConnectivityError("no permitted direct candidate was reachable")
    if mode == "direct":
        raise ConnectivityError("sender does not offer direct mode")
    if pair.relay_token is None:
        raise ConnectivityError("relay not available for this session")
    await sig.send_path("relay")
    return await RelayTransport.open(server, pair.relay_token)
