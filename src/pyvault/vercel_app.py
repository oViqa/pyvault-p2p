"""The same service as an ASGI application, for hosts that own the socket (Vercel Functions).

``pyvault serve`` uses the server of the ``websockets`` library. Here the host accepts the
connections, so a small adapter gives the rendezvous and the relay the few methods they need.
Nothing else differs: same rooms, tokens, limits, pages and headers.

Limits of this kind of hosting:
* Rooms live in the memory of one instance, and the host may run several. An instance that does not
  know a room or a token says so (``wrong_instance``), and the client connects again until it
  reaches the right one, a limited number of times.
* The host cuts a connection at the maximum duration of a function (``vercel.json``).
* The host reads a whole message before it gives it to us, and answers pings itself: the limits on
  message size before reading and on ping floods are its job.
* The host chooses the JavaScript of the page (docs/threat_model.md).

It refuses to start without an access secret, like ``--public-demo``.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
from collections import Counter
from collections.abc import Awaitable, Callable, MutableMapping
from dataclasses import replace
from typing import Any, cast

from websockets.asyncio.server import ServerConnection
from websockets.exceptions import ConnectionClosedError

from .config import (
    DEMO_SECRET_ENV,
    JOIN_TRIES,
    MAX_FRAME_SIZE,
    MAX_SIGNAL_MESSAGE,
    MIN_SECRET_LEN,
    PUBLIC_DEMO_LIMITS,
    RELAY_MAX_QUEUE,
    RELAY_PATH,
    SIGNAL_PATH,
    ServerLimits,
)
from .exceptions import UsageError
from .relay import RelayRegistry
from .signaling_server import Rendezvous, rate_key
from .web_files import SECURITY_HEADERS, check_origin, service_pages

Scope = MutableMapping[str, Any]
Receive = Callable[[], Awaitable[MutableMapping[str, Any]]]
Send = Callable[[MutableMapping[str, Any]], Awaitable[None]]

# Vercel writes these itself and replaces what a visitor sends.
VISITOR_HEADER = b"x-real-ip"
# The host cuts every connection after 300 s. Rooms end before that, so that somebody who joins at
# the last moment still has time to connect, and a room that nobody joins says that it expired.
# One wrong code costs JOIN_TRIES joins, so the limit allows ten wrong codes per minute.
VERCEL_LIMITS = replace(
    PUBLIC_DEMO_LIMITS,
    room_lifetime_s=290.0,
    several_instances=True,
    max_join_per_window=10 * JOIN_TRIES,
)
HOST_VARIABLES = ("VERCEL_PROJECT_PRODUCTION_URL", "VERCEL_BRANCH_URL", "VERCEL_URL")


class AsgiConnection:
    """What Rendezvous and RelayRegistry use of a ``ServerConnection``, on top of ASGI."""

    def __init__(self, receive: Receive, send: Send, max_size: int) -> None:
        self._receive, self._send, self._max_size = receive, send, max_size
        self._inbox: asyncio.Queue[str | bytes | None] = asyncio.Queue(RELAY_MAX_QUEUE)
        self._closed = False
        self._gone = asyncio.Event()
        self._reader = asyncio.ensure_future(self._read())
        self.ping_timeout: float | None = None
        self.transport = self

    async def _read(self) -> None:
        while True:
            try:
                event = await self._receive()
            except (OSError, RuntimeError):  # the host lost the visitor
                break
            if event["type"] != "websocket.receive":
                break
            data = event.get("bytes")
            if data is None:
                data = event.get("text") or ""
            if len(data) > self._max_size:
                break
            await self._inbox.put(data)  # a full queue stops the reading: backpressure
        self._gone.set()
        await self._inbox.put(None)

    async def wait_closed(self) -> None:
        await self._gone.wait()

    async def recv(self) -> str | bytes:
        data = None if self._closed else await self._inbox.get()
        if data is None:
            self._end()
            raise ConnectionClosedError(None, None)
        return data

    def __aiter__(self) -> AsgiConnection:
        return self

    async def __anext__(self) -> str | bytes:
        try:
            return await self.recv()
        except ConnectionClosedError:
            raise StopAsyncIteration from None

    async def send(self, data: str | bytes) -> None:
        if self._closed:
            raise ConnectionClosedError(None, None)
        kind = "text" if isinstance(data, str) else "bytes"
        try:
            await self._send({"type": "websocket.send", kind: data})
        except (OSError, RuntimeError):  # how ASGI servers report a visitor who left
            self._end()
            raise ConnectionClosedError(None, None) from None

    def _end(self) -> None:
        self._closed = True
        self._gone.set()
        self._reader.cancel()
        with contextlib.suppress(asyncio.QueueFull):  # full: then nobody waits in recv()
            self._inbox.put_nowait(None)

    async def close(self) -> None:
        if not self._closed:
            self._end()
            with contextlib.suppress(OSError, RuntimeError):
                await self._send({"type": "websocket.close", "code": 1000})

    def abort(self) -> None:
        self._end()


def _header(scope: Scope, name: bytes) -> str | None:
    values = [v for k, v in scope["headers"] if k.lower() == name]
    return values[0].decode("latin-1") if len(values) == 1 else None


class Service:
    def __init__(self, secret: str, origins: set[str], limits: ServerLimits) -> None:
        if len(secret) < MIN_SECRET_LEN:
            raise UsageError(f"${DEMO_SECRET_ENV} needs at least {MIN_SECRET_LEN} characters")
        self.origins, self.limits = origins, limits
        self.relay = RelayRegistry(limits)
        self.rendezvous = Rendezvous(limits, self.relay, secret)
        self.pages = service_pages(access_required=True)
        self._active: Counter[str] = Counter()  # open sockets of each visitor

    @property
    def active(self) -> int:
        return self._active.total()

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http":
            await self._page(scope, send)
        elif scope["type"] == "websocket":
            await self._socket(scope, receive, send)
        elif scope["type"] == "lifespan":
            while (await receive())["type"] != "lifespan.shutdown":
                await send({"type": "lifespan.startup.complete"})
            await send({"type": "lifespan.shutdown.complete"})

    async def _page(self, scope: Scope, send: Send) -> None:
        status, kind, body = 404, "text/plain; charset=utf-8", b"not found\n"
        if scope["method"] not in ("GET", "HEAD"):
            status, body = 405, b"method not allowed\n"
        elif scope["path"] == "/healthz":
            status, body = 200, b"ok\n"
        elif make_page := self.pages.get(scope["path"]):
            page = make_page()
            status, kind, body = 200, page.content_type, page.body
        headers = {**SECURITY_HEADERS, "Content-Type": kind, "Content-Length": str(len(body))}
        raw = [(k.lower().encode(), v.encode()) for k, v in headers.items()]
        await send({"type": "http.response.start", "status": status, "headers": raw})
        sent = b"" if scope["method"] == "HEAD" else body
        await send({"type": "http.response.body", "body": sent})

    async def _socket(self, scope: Scope, receive: Receive, send: Send) -> None:
        if (await receive())["type"] != "websocket.connect":
            return
        path, has_origin = scope["path"], any(k.lower() == b"origin" for k, _ in scope["headers"])
        # The command line sends no Origin. A web page always does, so it must be listed.
        refused = has_origin and _header(scope, b"origin") not in self.origins
        # Without the header, everybody counts as one visitor: the safe side.
        address = _header(scope, VISITOR_HEADER) or "?"
        key = rate_key(address)
        full = (
            self.active >= self.limits.max_connections
            or self._active[key] >= self.limits.max_connections_per_address
        )
        if path not in (SIGNAL_PATH, RELAY_PATH) or refused or full:
            await send({"type": "websocket.close", "code": 1008})  # before accept: HTTP 403
            return
        signal = path == SIGNAL_PATH
        self._active[key] += 1  # before the first wait, so that the check above stays true
        conn: AsgiConnection | None = None
        try:
            await send({"type": "websocket.accept"})
            conn = AsgiConnection(receive, send, MAX_SIGNAL_MESSAGE if signal else MAX_FRAME_SIZE)
            if signal:
                await self.rendezvous.handle(cast(ServerConnection, conn), address)
            else:
                await self.relay.handle(cast(ServerConnection, conn))
        finally:
            self._active[key] -= 1
            if not self._active[key]:
                del self._active[key]
            if conn is not None:
                await conn.close()


def create_app() -> Service:
    hosts = [f"https://{h}" for name in HOST_VARIABLES if (h := os.environ.get(name))]
    origins = {check_origin(o) for o in hosts}
    return Service(os.environ.get(DEMO_SECRET_ENV, ""), origins, VERCEL_LIMITS)
