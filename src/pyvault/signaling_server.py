"""Rendezvous service (/signal) and process entry point that also mounts the relay (/relay).

The rendezvous only pairs two clients. It never sees handshake bytes, file names, sizes,
hashes, contents or keys. State is in memory only and is bounded:

* a room lives at most ``room_lifetime_s`` unpaired and is consumed on pairing,
* at most ``max_rooms`` rooms exist, creation and join are rate limited per source address,
* the rate-limit table itself is capped at ``max_rate_entries`` addresses.

Behind a tunnel every client appears as 127.0.0.1, so the per-address limit becomes a global
one, unless the service is told which header carries the visitor address (``client_ip_header``).
That header is believed only from a loopback connection, which is where the tunnel program is.
"""

from __future__ import annotations

import asyncio
import contextlib
import functools
import hmac
import ipaddress
import json
import logging
import secrets
import time
from collections import Counter, OrderedDict, deque
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from http import HTTPStatus
from typing import Any, cast

from websockets.asyncio.server import Server, ServerConnection, serve
from websockets.datastructures import Headers
from websockets.exceptions import ConnectionClosed
from websockets.http11 import Request, Response
from websockets.typing import Origin

from .config import (
    CLOSE_TIMEOUT_S,
    FIRST_MESSAGE_TIMEOUT_S,
    MAX_CANDIDATES,
    MAX_FRAME_SIZE,
    MAX_SIGNAL_MESSAGE,
    MAX_WRITE_BUFFER,
    OPEN_TIMEOUT_S,
    RELAY_MAX_QUEUE,
    RELAY_PATH,
    SIGNAL_PATH,
    SIGNAL_VERSION,
    WRONG_INSTANCE,
    ServerLimits,
)
from .exceptions import UsageError
from .relay import OnEnd, RelayRegistry, close_ws
from .web_files import SECURITY_HEADERS, Page, Pages

log = logging.getLogger("pyvault.server")

CAPS = frozenset({"direct", "relay"})
MAX_FORWARDED_PER_PEER = 8
Clock = Callable[[], float]


# ---------------------------------------------------------------- room codes


def new_room_code() -> str:
    """Uniform 6-digit code from the OS CSPRNG, leading zeroes kept. Never used as a key."""
    return f"{secrets.randbelow(1_000_000):06d}"


def normalize_room_code(text: str) -> str:
    """Accept '739412', '739-412' or '739 412'. Anything else is rejected."""
    cleaned = text.strip().replace("-", "").replace(" ", "")
    if len(cleaned) != 6 or not cleaned.isascii() or not cleaned.isdigit():
        raise ValueError("room code must be six digits")
    return cleaned


def format_room_code(code: str) -> str:
    return f"{code[:3]}-{code[3:]}"


# ---------------------------------------------------------------- message validation


class BadMessage(Exception):
    def __init__(self, code: str = "bad_message") -> None:
        super().__init__(code)
        self.code = code


def _no_duplicates(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in pairs:
        if k in out:
            raise BadMessage()
        out[k] = v
    return out


def parse_signal(raw: str | bytes, allowed: dict[str, tuple[set[str], set[str]]]) -> dict[str, Any]:
    """Parse one signaling message.

    ``allowed`` maps message type -> (required fields, optional fields), excluding v/type.
    Binary frames, oversize text, duplicate keys, unknown keys or versions are rejected.
    """
    if not isinstance(raw, str):
        raise BadMessage()
    if len(raw.encode("utf-8")) > MAX_SIGNAL_MESSAGE:
        raise BadMessage("too_large")
    try:
        msg = json.loads(raw, object_pairs_hook=_no_duplicates)
    except (ValueError, RecursionError) as exc:
        raise BadMessage() from exc
    if not isinstance(msg, dict):
        raise BadMessage()
    if msg.get("v") != SIGNAL_VERSION or type(msg.get("v")) is not int:
        raise BadMessage("unsupported_version")
    mtype = msg.get("type")
    if not isinstance(mtype, str) or mtype not in allowed:
        raise BadMessage("unexpected_type")
    required, optional = allowed[mtype]
    keys = set(msg) - {"v", "type"}
    if not required <= keys or not keys <= (required | optional):
        raise BadMessage()
    return msg


def check_caps(value: Any) -> list[str]:
    if (
        not isinstance(value, list)
        or not 1 <= len(value) <= len(CAPS)
        or not all(isinstance(c, str) and c in CAPS for c in value)
        or len(set(value)) != len(value)
    ):
        raise BadMessage()
    return list(value)


def check_candidates(value: Any) -> list[dict[str, Any]]:
    """Numeric IP literals only, bounded count, no unspecified/multicast/reserved targets."""
    if not isinstance(value, list) or len(value) > MAX_CANDIDATES:
        raise BadMessage()
    out = []
    for c in value:
        if not isinstance(c, dict) or set(c) != {"host", "port"}:
            raise BadMessage()
        host, port = c["host"], c["port"]
        if not isinstance(host, str) or type(port) is not int or not 1 <= port <= 65535:
            raise BadMessage()
        try:
            ip = ipaddress.ip_address(host)
        except ValueError as exc:
            raise BadMessage() from exc
        # ::1 is inside a reserved block, but it is an ordinary loopback address.
        if ip.is_unspecified or ip.is_multicast or (ip.is_reserved and not ip.is_loopback):
            raise BadMessage()
        if isinstance(ip, ipaddress.IPv4Address) and ip == ipaddress.IPv4Address("255.255.255.255"):
            raise BadMessage()
        out.append({"host": str(ip), "port": port})
    return out


def check_access(msg: dict[str, Any], secret: str | None) -> None:
    if secret is None:
        return
    given = msg.get("access")
    # surrogatepass: JSON may carry a lone surrogate (\ud800), which strict UTF-8 cannot encode.
    if not isinstance(given, str) or not hmac.compare_digest(
        given.encode("utf-8", "surrogatepass"), secret.encode("utf-8", "surrogatepass")
    ):
        raise BadMessage("access_denied")


def dumps(mtype: str, **fields: Any) -> str:
    return json.dumps({"v": SIGNAL_VERSION, "type": mtype, **fields}, separators=(",", ":"))


# ---------------------------------------------------------------- rate limiting


def rate_key(addr: str) -> str:
    """The address to count. One IPv6 user usually owns a whole /64, so it counts as one."""
    try:
        ip = ipaddress.ip_address(addr)
    except ValueError:
        return addr
    if isinstance(ip, ipaddress.IPv4Address):
        return str(ip)
    if ip.ipv4_mapped is not None:
        return str(ip.ipv4_mapped)
    return str(ipaddress.IPv6Network((int(ip), 64), strict=False))


def is_loopback(addr: str) -> bool:
    try:
        return ipaddress.ip_address(addr).is_loopback
    except ValueError:
        return False


def client_address(conn: ServerConnection, trusted_header: str | None) -> str:
    """Who to count. The header is used only when the connection comes from this computer, where
    the tunnel program runs; from anywhere else a client could write what it likes in it."""
    remote = str(conn.remote_address[0]) if conn.remote_address else "?"
    if trusted_header is None or conn.request is None or not is_loopback(remote):
        return remote
    values = conn.request.headers.get_all(trusted_header)
    try:
        return str(ipaddress.ip_address(values[0].strip())) if len(values) == 1 else remote
    except ValueError:
        return remote


class RateLimiter:
    """Sliding-window counter per address with a hard cap on tracked addresses."""

    def __init__(self, limit: int, window: float, max_entries: int, clock: Clock) -> None:
        self.limit, self.window, self.max_entries, self.clock = limit, window, max_entries, clock
        self._hits: OrderedDict[str, deque[float]] = OrderedDict()

    def allow(self, key: str) -> bool:
        now = self.clock()
        hits = self._hits.pop(key, None) or deque()
        while hits and now - hits[0] >= self.window:
            hits.popleft()
        allowed = len(hits) < self.limit
        if allowed:
            hits.append(now)
        self._hits[key] = hits  # re-insert as most recent
        while len(self._hits) > self.max_entries:
            self._hits.popitem(last=False)
        return allowed

    def __len__(self) -> int:
        return len(self._hits)


# ---------------------------------------------------------------- rooms


@dataclass
class Peer:
    conn: ServerConnection
    caps: list[str]
    inbox: asyncio.Queue[str] = field(default_factory=lambda: asyncio.Queue(maxsize=4))


@dataclass
class Room:
    code: str
    created: float
    sender: Peer
    candidates: list[dict[str, Any]]
    paired: asyncio.Event = field(default_factory=asyncio.Event)
    receiver: Peer | None = None
    sender_token: str | None = field(default=None, repr=False)
    tokens: tuple[str, str] | None = field(default=None, repr=False)
    closed: asyncio.Event = field(default_factory=asyncio.Event)
    sender_ready: asyncio.Event = field(default_factory=asyncio.Event)


class Rendezvous:
    def __init__(
        self,
        limits: ServerLimits,
        relay: RelayRegistry,
        demo_secret: str | None = None,
        clock: Clock = time.monotonic,
    ) -> None:
        self.limits, self.relay, self.demo_secret, self.clock = limits, relay, demo_secret, clock
        self.rooms: dict[str, Room] = {}
        self.register_rl = RateLimiter(
            limits.max_register_per_window, limits.rate_window_s, limits.max_rate_entries, clock
        )
        self.join_rl = RateLimiter(
            limits.max_join_per_window, limits.rate_window_s, limits.max_rate_entries, clock
        )
        self.denied_rl = RateLimiter(
            limits.max_access_failures_per_window,
            limits.rate_window_s,
            limits.max_rate_entries,
            clock,
        )

    def _check_access(self, msg: dict[str, Any], addr: str) -> None:
        """Only failures are counted, so a right secret always works: behind a tunnel all
        clients share one address, and one of them must not lock out the others."""
        try:
            check_access(msg, self.demo_secret)
        except BadMessage:
            if not self.denied_rl.allow(addr):
                raise BadMessage("rate_limited") from None
            raise

    def expire_rooms(self) -> None:
        now = self.clock()
        for code in [
            c
            for c, r in self.rooms.items()
            if not r.paired.is_set() and now - r.created >= self.limits.room_lifetime_s
        ]:
            room = self.rooms.pop(code)
            room.closed.set()

    async def handle(self, conn: ServerConnection, address: str) -> None:
        addr = rate_key(address)
        try:
            async with asyncio.timeout(FIRST_MESSAGE_TIMEOUT_S):
                raw = await conn.recv()
            msg = parse_signal(
                raw,
                {
                    "register": ({"caps"}, {"candidates", "access"}),
                    "join": ({"room", "caps"}, {"access"}),
                },
            )
            self._check_access(msg, addr)
            if msg["type"] == "register":
                await self._sender(conn, addr, msg)
            else:
                await self._receiver(conn, addr, msg)
        except BadMessage as exc:
            await _send_error(conn, exc.code)
        except TimeoutError:
            await _send_error(conn, "timeout")
        except ConnectionClosed:
            pass
        finally:
            await close_ws(conn)

    async def _sender(self, conn: ServerConnection, addr: str, msg: dict[str, Any]) -> None:
        caps = check_caps(msg["caps"])
        candidates = check_candidates(msg.get("candidates", []))
        if candidates and "direct" not in caps:
            raise BadMessage()
        self.expire_rooms()
        if not self.register_rl.allow(addr):
            raise BadMessage("rate_limited")
        if len(self.rooms) >= self.limits.max_rooms:
            raise BadMessage("server_busy")
        code = new_room_code()
        while code in self.rooms:  # collision: draw a fresh code
            code = new_room_code()
        room = Room(code, self.clock(), Peer(conn, caps), candidates)
        self.rooms[code] = room
        try:
            await _send(
                conn, dumps("registered", room=code, expires_in=int(self.limits.room_lifetime_s))
            )
            try:
                async with asyncio.timeout(self.limits.room_lifetime_s):
                    await _wait_or_disconnect(conn, room.paired)
            except TimeoutError:
                raise BadMessage("expired") from None
            if not room.paired.is_set():
                return  # sender left before pairing
            if room.receiver is None:
                return
            await _send(
                conn, dumps("paired", peer_caps=room.receiver.caps, relay_token=room.sender_token)
            )
            room.sender_ready.set()
            await self._forward_session(room, room.sender, room.receiver, {"leave"})
        finally:
            if self.rooms.get(code) is room:
                del self.rooms[code]
            room.sender_ready.set()  # unblock the receiver side if we failed before "paired"
            room.closed.set()

    async def _receiver(self, conn: ServerConnection, addr: str, msg: dict[str, Any]) -> None:
        caps = check_caps(msg["caps"])
        if not isinstance(msg["room"], str):
            raise BadMessage()
        if not self.join_rl.allow(addr):
            raise BadMessage("rate_limited")
        self.expire_rooms()
        try:
            code = normalize_room_code(msg["room"])
        except ValueError:
            raise BadMessage("room_unavailable") from None
        room = self.rooms.get(code)
        # Atomic check-and-claim: no await between the lookup and the claim.
        if room is None or room.paired.is_set():
            several = self.limits.several_instances
            raise BadMessage(WRONG_INSTANCE if several else "room_unavailable")
        del self.rooms[code]  # consumed: the code can never be joined again
        room.receiver = Peer(conn, caps)
        tokens = None
        if "relay" in caps and "relay" in room.sender.caps:
            tokens = self.relay.issue_pair()
        room.sender_token = tokens[0] if tokens else None
        room.tokens = tokens
        room.paired.set()
        reply = dumps(
            "paired",
            peer_caps=room.sender.caps,
            candidates=room.candidates if "direct" in caps else [],
            relay_token=tokens[1] if tokens else None,
        )
        try:
            await _send(conn, reply)
            await self._forward_session(room, room.receiver, room.sender, {"path", "leave"})
        finally:
            # Clients leave only after both relay legs are connected (revoke then does nothing).
            # If they left earlier, free the relay slot now instead of after the token lifetime.
            if tokens:
                self.relay.revoke(tokens)

    async def _forward_session(self, room: Room, me: Peer, other: Peer, may_send: set[str]) -> None:
        """Relay a few small control messages to the paired peer until leave or lifetime."""
        schemas: dict[str, tuple[set[str], set[str]]] = {
            "path": ({"path"}, set()),
            "leave": (set(), set()),
        }
        allowed = {k: v for k, v in schemas.items() if k in may_send}
        forwarded = 0
        try:
            async with asyncio.timeout(self.limits.session_lifetime_s):
                async for raw in me.conn:
                    msg = parse_signal(raw, allowed)
                    if msg["type"] == "path":
                        if msg["path"] not in ("direct", "relay"):
                            raise BadMessage()
                        if msg["path"] == "direct" and room.tokens:
                            self.relay.revoke(room.tokens)  # unused relay authorization
                    forwarded += 1
                    if forwarded > MAX_FORWARDED_PER_PEER:
                        raise BadMessage("too_many_messages")
                    await room.sender_ready.wait()  # never overtake the sender's "paired"
                    try:
                        await _send(other.conn, raw)
                    except ConnectionClosed:
                        break
                    if msg["type"] == "leave":
                        break
        except TimeoutError:
            pass
        finally:
            room.closed.set()
            await close_ws(other.conn)


async def _wait_or_disconnect(conn: ServerConnection, event: asyncio.Event) -> None:
    """Wait for ``event`` while detecting that the waiting client disconnected or spoke."""
    waiter = asyncio.ensure_future(event.wait())
    reader = asyncio.ensure_future(conn.recv())
    try:
        done, _ = await asyncio.wait({waiter, reader}, return_when=asyncio.FIRST_COMPLETED)
        if reader in done and not event.is_set():
            exc = reader.exception()
            if exc is None:
                raise BadMessage("unexpected_type")  # sender must stay silent while waiting
    finally:
        for t in (waiter, reader):
            t.cancel()
        await asyncio.gather(waiter, reader, return_exceptions=True)


async def _send(conn: ServerConnection, text: str | bytes) -> None:
    """send() waits for the write buffer, so a client that does not read needs a deadline."""
    async with asyncio.timeout(CLOSE_TIMEOUT_S):
        await conn.send(text)


async def _send_error(conn: ServerConnection, code: str) -> None:
    with contextlib.suppress(ConnectionClosed, TimeoutError):
        await _send(conn, dumps("error", code=code))


# ---------------------------------------------------------------- process


class Doorstep:
    """Bounds the sockets that are open but have not finished the WebSocket handshake.

    ``max_connections`` counts only after the handshake, so silent sockets could use up all the
    open files of the process. When the doorstep is full, the one that has waited longest is cut:
    an honest client needs a few milliseconds here, so a slow trickle of silent sockets does not
    keep it out. A flood of them still can (docs/threat_model.md).
    """

    def __init__(self, limit: int) -> None:
        self.limit = limit
        self._waiting: OrderedDict[ServerConnection, None] = OrderedDict()

    def arrive(self, conn: ServerConnection) -> None:
        if len(self._waiting) >= self.limit:
            oldest, _ = self._waiting.popitem(last=False)
            oldest.transport.abort()
        self._waiting[conn] = None

    def leave(self, conn: ServerConnection) -> None:
        self._waiting.pop(conn, None)

    def __len__(self) -> int:
        return len(self._waiting)


class BoundedConnection(ServerConnection):
    """Counts the connection from the moment the socket opens, and limits what a client that sends
    pings but never reads the pongs can make us store.

    websockets answers pings by itself, even before admission, and puts no limit on the pongs that
    wait to be sent. This overrides its method that writes to the socket:

    * all pending frames go out in one write (asyncio adds up its whole buffer at every write, so
      thousands of tiny pongs would block the service for minutes),
    * a connection with too much unread output is cut.
    """

    def __init__(self, *args: Any, doorstep: Doorstep, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.doorstep = doorstep

    def connection_made(self, transport: asyncio.BaseTransport) -> None:
        super().connection_made(transport)
        self.doorstep.arrive(self)

    def connection_lost(self, exc: Exception | None) -> None:
        self.doorstep.leave(self)
        super().connection_lost(exc)

    def send_data(self) -> None:
        frames = self.protocol.data_to_send()
        if data := b"".join(frames):
            self.transport.write(data)
        if self.transport.get_write_buffer_size() > MAX_WRITE_BUFFER:
            self.transport.abort()
        elif b"" in frames:  # websockets marks the end of the stream this way
            with contextlib.suppress(OSError):  # the client is already gone
                self.transport.write_eof()


def _page_response(page: Page) -> Response:
    headers = Headers(SECURITY_HEADERS)
    headers["Content-Type"] = page.content_type
    headers["Content-Length"] = str(len(page.body))
    headers["Connection"] = "close"
    return Response(HTTPStatus.OK, "OK", headers, page.body)


def _make_router(
    rendezvous: Rendezvous,
    relay: RelayRegistry,
    limits: ServerLimits,
    pages: Pages,
    doorstep: Doorstep,
    client_ip_header: str | None,
) -> tuple[Any, Any]:
    active: Counter[str] = Counter()

    def process_request(conn: ServerConnection, request: Request) -> Response | None:
        path = request.path.split("?", 1)[0]
        if path == "/healthz":
            return conn.respond(HTTPStatus.OK, "ok\n")
        if path in (SIGNAL_PATH, RELAY_PATH):
            return None
        if make_page := pages.get(path):
            return _page_response(make_page())
        return Response(HTTPStatus.NOT_FOUND, "Not Found", Headers(), b"not found\n")

    async def handler(conn: ServerConnection) -> None:
        doorstep.leave(conn)
        address = client_address(conn, client_ip_header)
        key = rate_key(address)
        full = active.total() >= limits.max_connections  # before any admission check
        # Loopback is many people when a tunnel hides their addresses.
        if full or (active[key] >= limits.max_connections_per_address and not is_loopback(address)):
            await _send_error(conn, "server_busy")
            await close_ws(conn)
            return
        active[key] += 1
        try:
            await route(conn, address)
        finally:
            active[key] -= 1
            if not active[key]:
                del active[key]

    async def route(conn: ServerConnection, address: str) -> None:
        if conn.request is None:
            return
        path = conn.request.path.split("?", 1)[0]
        if path == SIGNAL_PATH:
            # websockets sets one max_size per server; tighten it for signaling connections.
            conn.protocol.max_message_size = MAX_SIGNAL_MESSAGE
            await rendezvous.handle(conn, address)
        else:
            await relay.handle(conn)

    return process_request, handler


async def start_server(
    host: str,
    port: int,
    limits: ServerLimits | None = None,
    demo_secret: str | None = None,
    clock: Clock = time.monotonic,
    *,
    web_origins: Sequence[str] = (),
    pages: Pages | None = None,
    on_session_end: OnEnd | None = None,
    client_ip_header: str | None = None,
) -> tuple[Server, Rendezvous, RelayRegistry]:
    """Without ``web_origins`` and ``pages`` the service refuses every web page."""
    limits = limits or ServerLimits()
    relay = RelayRegistry(limits, clock, on_session_end)
    rendezvous = Rendezvous(limits, relay, demo_secret, clock)
    doorstep = Doorstep(limits.max_pending_handshakes)
    process_request, handler = _make_router(
        rendezvous, relay, limits, pages or {}, doorstep, client_ip_header
    )
    server = await serve(
        handler,
        host,
        port,
        process_request=process_request,
        compression=None,  # encrypted payloads do not compress; avoids compression side channels
        max_size=MAX_FRAME_SIZE,
        max_queue=RELAY_MAX_QUEUE,
        # None: the command line sends no Origin. A web page always does, so it must be listed.
        origins=[None, *(Origin(o) for o in web_origins)],
        create_connection=cast(Any, functools.partial(BoundedConnection, doorstep=doorstep)),
        open_timeout=OPEN_TIMEOUT_S,
        server_header=None,
    )
    return server, rendezvous, relay


async def run_forever(
    host: str,
    port: int,
    limits: ServerLimits,
    demo_secret: str | None,
    *,
    web_origins: Sequence[str] = (),
    pages: Pages | None = None,
    on_session_end: OnEnd | None = None,
    client_ip_header: str | None = None,
) -> None:
    try:
        server, _, _ = await start_server(
            host,
            port,
            limits,
            demo_secret,
            web_origins=web_origins,
            pages=pages,
            on_session_end=on_session_end,
            client_ip_header=client_ip_header,
        )
    except OSError as exc:
        raise UsageError(f"cannot listen on {host}:{port}: {exc.strerror or exc}") from exc
    async with server:
        await server.serve_forever()
