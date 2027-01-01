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
from collections.abc import Callable, Iterable, Sequence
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
    RELAY_TRIES,
    RETRY_DELAY_S,
    SIGNAL_VERSION,
    WRONG_INSTANCE,
)
from .exceptions import (
    ConnectionLostError,
    ConnectivityError,
    ProtocolError,
    UsageError,
    WrongInstanceError,
)
from .protocol import decode_frame, encode_frame, read_frame
from .relay import close_ws
from .signaling_client import (
    PairInfo,
    SignalingClient,
    is_loopback_url,
    proxy_setting,
    safe_code,
    ws_url,
)
from .signaling_server import BadMessage, parse_signal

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
                raise ConnectionLostError("frame send timed out") from exc
            except (ConnectionError, OSError) as exc:
                raise ConnectionLostError("connection lost while sending") from exc

    async def receive_frame(self, timeout: float = FRAME_READ_TIMEOUT_S) -> bytes:
        try:
            return await read_frame(self.reader, timeout)
        except (ConnectionError, OSError) as exc:
            raise ConnectionLostError("connection lost while receiving") from exc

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
        for _ in range(RELAY_TRIES - 1):
            with contextlib.suppress(WrongInstanceError):
                return await cls._open(server, token, wait)
            await asyncio.sleep(RETRY_DELAY_S)
        return await cls._open(server, token, wait)

    @classmethod
    async def _open(cls, server: str, token: str, wait: float) -> RelayTransport:
        url = ws_url(server, RELAY_PATH)
        try:
            ws = await connect(
                url,
                compression=None,
                max_size=MAX_FRAME_SIZE,
                max_queue=RELAY_MAX_QUEUE,
                open_timeout=10,
                ping_timeout=None,  # a pong can wait behind data; every frame has a deadline
                proxy=proxy_setting(url),
            )
        except (OSError, InvalidHandshake, InvalidURI, TimeoutError) as exc:
            raise ConnectivityError(f"cannot reach relay ({type(exc).__name__})") from exc
        try:
            async with asyncio.timeout(wait):
                await ws.send(
                    json.dumps({"v": SIGNAL_VERSION, "type": "relay_auth", "token": token})
                )
                raw = await ws.recv()
            msg = json.loads(raw) if isinstance(raw, str) else None
            if not isinstance(msg, dict) or msg.get("type") != "relay_ready":
                code = msg.get("code") if isinstance(msg, dict) else None
                if code == WRONG_INSTANCE:
                    raise WrongInstanceError("the relay does not know this session")
                raise ConnectivityError(f"relay refused: {safe_code(code)}")
        except (ConnectionClosed, TimeoutError, ValueError, RecursionError) as exc:
            await close_ws(ws)
            raise ConnectivityError("relay did not pair both peers") from exc
        except BaseException:  # also a cancellation
            await close_ws(ws)
            raise
        return cls(ws)

    async def send_frame(self, body: bytes) -> None:
        async with self._wlock:
            try:
                async with asyncio.timeout(FRAME_SEND_TIMEOUT_S):
                    await self.ws.send(encode_frame(body))  # one full frame per binary message
            except TimeoutError as exc:
                raise ConnectionLostError("frame send timed out") from exc
            except ConnectionClosed as exc:
                raise ConnectionLostError("relay connection lost while sending") from exc

    async def receive_frame(self, timeout: float = FRAME_READ_TIMEOUT_S) -> bytes:
        try:
            async with asyncio.timeout(timeout):
                msg = await self.ws.recv()
        except TimeoutError as exc:
            raise ConnectionLostError("frame read timed out") from exc
        except ConnectionClosed as exc:
            raise ConnectionLostError("relay connection closed") from exc
        if isinstance(msg, str):
            raise _relay_text_error(msg)
        return decode_frame(msg)

    async def close(self) -> None:
        await close_ws(self.ws)


def _relay_text_error(text: str) -> ProtocolError:
    """The relay explains why it ends a session with a text error. Any other text is a violation.
    The session is over in both cases."""
    try:
        code = parse_signal(text, {"error": ({"code"}, set())})["code"]
    except BadMessage:
        code = None
    if code is None or safe_code(code) != code:
        return ProtocolError("unexpected text message on relay")
    return ConnectionLostError(f"the relay ended the session: {code}")


# ---------------------------------------------------------------- candidate policy


def parse_networks(nets: Iterable[str]) -> list[ipaddress.IPv4Network | ipaddress.IPv6Network]:
    try:
        return [ipaddress.ip_network(n, strict=False) for n in nets]
    except ValueError as exc:
        raise UsageError(f"invalid network: {exc}") from exc


def permitted_networks(
    server: str, nets: Sequence[str]
) -> list[ipaddress.IPv4Network | ipaddress.IPv6Network]:
    """The networks the receiver may connect to.

    The loopback default only makes sense when the server runs on this computer too. A remote
    server could otherwise make the receiver connect to its own local services.
    """
    if tuple(nets) == DEFAULT_DIRECT_NETS and not is_loopback_url(server):
        return []
    return parse_networks(nets)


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
        if ip.is_unspecified or ip.is_multicast or (ip.is_reserved and not ip.is_loopback):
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
    claimed: bool = False  # True once a session owns the accepted connection

    async def close(self) -> None:
        # Stop listening only. Do not await wait_closed(): since Python 3.12 it also waits for
        # the accepted connection, which the session still uses.
        self.server.close()
        if not self.accepted.done():
            self.accepted.cancel()
        elif not self.claimed and not self.accepted.cancelled():
            self.accepted.result()[1].close()  # accepted, but path selection failed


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
    mode: Mode = "auto",
) -> Transport:
    """Sender side: wait for the receiver's path decision, then complete that path only.

    The decision arrives through the server, so it must also fit the ``mode`` the user chose.
    """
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
            listener.claimed = True
            return TcpTransport(reader, writer)
        if mode == "direct":
            raise ConnectivityError("peer chose relay but relay mode is off")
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
                    try:
                        await sig.send_path("direct")
                    except BaseException:
                        writer.close()
                        raise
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


# ---------------------------------------------------------------- pairing + path in one call


async def host_session(
    server: str,
    mode: Mode,
    bind_host: str,
    advertise: str | None,
    access: str | None,
    report: Callable[[str], None],
    on_room: Callable[[str], None],
) -> Transport:
    """Create a room, wait for the peer and return the established transport."""
    listener: DirectListener | None = None
    caps = sender_caps(mode)
    candidates: list[dict[str, Any]] = []
    if "direct" in caps:
        listener = await open_listener(bind_host)
        adv = advertise or bind_host
        if adv not in ("0.0.0.0", "::"):  # noqa: S104 # nosec B104 - we refuse to advertise it
            candidates.append({"host": adv, "port": listener.port})
    transport: Transport | None = None
    try:
        async with SignalingClient(server, access) as sig:
            on_room(await sig.register(caps, candidates))
            pair = await sig.wait_paired()
            report("paired; waiting for the peer's path decision")
            transport = await sender_establish(sig, pair, listener, server, mode=mode)
            await sig.leave()
    except BaseException:  # also a cancellation while leaving the room
        if transport is not None:
            await transport.close()
        raise
    finally:
        if listener is not None:
            await listener.close()  # keeps the connection if a session claimed it
    report(f"path established: {transport.kind}")
    return transport


async def join_session(
    server: str,
    room: str,
    mode: Mode,
    direct_nets: Sequence[str],
    access: str | None,
    report: Callable[[str], None],
) -> Transport:
    """Join a room, choose the path and return the established transport."""
    nets = permitted_networks(server, direct_nets)
    transport: Transport | None = None
    try:
        async with SignalingClient(server, access) as sig:
            pair = await sig.join(room, sender_caps(mode))
            report("paired; choosing a path")
            transport = await receiver_establish(sig, pair, mode, server, nets)
            await sig.leave()
    except BaseException:  # also a cancellation while leaving the room
        if transport is not None:
            await transport.close()
        raise
    report(f"path established: {transport.kind}")
    return transport
