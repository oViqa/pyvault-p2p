"""Live relay (/relay): joins exactly two authorized WebSocket legs and forwards frames.

What the relay can see: public handshake values, frame lengths and types, record counters,
timing, byte volume and client addresses. What it cannot see: private keys, derived keys, file
names, metadata or contents (all inside AES-GCM records). It stores nothing.

The relay can compute the SAS: all its inputs are in the handshake that it forwards in clear.
The SAS is not a secret. It protects the users because of the commitment order (an attacker must
choose its values before it can know the result) and because they compare it over an authentic
channel. It is still never logged.

Admission: the first message on a leg must be a text ``relay_auth`` carrying a single-use,
short-lived random token that the rendezvous delivered over the signaling channel. That channel
hides the token from the network only with ``wss://``; ``ws://`` is meant for loopback.
The relay never opens outbound connections, so a client cannot make it reach an arbitrary host.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import secrets
import time
from collections.abc import Callable
from dataclasses import dataclass, field

from websockets.asyncio.connection import Connection
from websockets.asyncio.server import ServerConnection
from websockets.exceptions import ConnectionClosed, ConnectionClosedError

from .config import (
    CLOSE_TIMEOUT_S,
    FIRST_MESSAGE_TIMEOUT_S,
    RELAY_TOKEN_BYTES,
    SIGNAL_VERSION,
    WRONG_INSTANCE,
    ServerLimits,
)
from .exceptions import ProtocolError
from .protocol import MsgType, decode_frame

log = logging.getLogger("pyvault.relay")
AUTH_TIMEOUT_S = FIRST_MESSAGE_TIMEOUT_S
Clock = Callable[[], float]


class SessionLimit(Exception):
    """The session reached a limit. The code is sent to both clients."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


async def close_ws(ws: Connection) -> None:
    """Close, but never wait long: close() first waits for the write buffer, without a deadline,
    so a peer that stops reading could block it forever."""
    try:
        with contextlib.suppress(TimeoutError):
            async with asyncio.timeout(CLOSE_TIMEOUT_S):
                await ws.close()
    finally:
        ws.transport.abort()  # no effect if already closed


@dataclass(frozen=True)
class SessionSummary:
    """All that is kept about a session: no address, token, room or time."""

    outcome: str  # finished: a result record went through; cut: by a limit or bad data; stopped
    bytes_relayed: int
    seconds: float


class UnknownTokenError(ProtocolError):
    """Never issued here, already used, or expired."""


OnEnd = Callable[[SessionSummary], None]


@dataclass
class RelaySession:
    sid: int
    issued: float
    legs: dict[str, ServerConnection] = field(default_factory=dict)
    both: asyncio.Event = field(default_factory=asyncio.Event)
    done: asyncio.Event = field(default_factory=asyncio.Event)
    bytes_forwarded: int = 0
    last_activity: float = 0.0
    started: float = 0.0
    outcome: str = "stopped"


class RelayRegistry:
    def __init__(
        self, limits: ServerLimits, clock: Clock = time.monotonic, on_end: OnEnd | None = None
    ) -> None:
        self.limits, self.clock, self._on_end = limits, clock, on_end
        self._tokens: dict[str, tuple[RelaySession, str]] = {}
        self._sessions: dict[int, RelaySession] = {}
        self._next = 0

    # -- issuing ---------------------------------------------------------------------------
    def _purge(self) -> None:
        now = self.clock()
        for tok, (sess, _) in list(self._tokens.items()):
            if now - sess.issued >= self.limits.relay_token_lifetime_s:
                del self._tokens[tok]
        for sid, sess in list(self._sessions.items()):
            if not sess.legs and now - sess.issued >= self.limits.relay_token_lifetime_s:
                del self._sessions[sid]

    def revoke(self, tokens: tuple[str, str]) -> None:
        """Withdraw a pair that nobody uses: the peers chose direct, or they are gone.

        Once a leg is connected this does nothing, so its peer can still join. The token
        lifetime then bounds the wait.
        """
        for tok in tokens:
            entry = self._tokens.get(tok)
            if entry and not entry[0].legs:
                del self._tokens[tok]
                self._sessions.pop(entry[0].sid, None)

    def issue_pair(self) -> tuple[str, str] | None:
        """Return (sender_token, receiver_token), or None when the relay is at capacity."""
        self._purge()
        if len(self._sessions) >= self.limits.max_relay_sessions:
            return None
        self._next += 1
        sess = RelaySession(self._next, self.clock())
        self._sessions[sess.sid] = sess
        s_tok = secrets.token_urlsafe(RELAY_TOKEN_BYTES)
        r_tok = secrets.token_urlsafe(RELAY_TOKEN_BYTES)
        self._tokens[s_tok] = (sess, "S")
        self._tokens[r_tok] = (sess, "R")
        return s_tok, r_tok

    @property
    def active_sessions(self) -> int:
        return len(self._sessions)

    @property
    def outstanding_tokens(self) -> int:
        return len(self._tokens)

    # -- serving ---------------------------------------------------------------------------
    async def handle(self, conn: ServerConnection) -> None:
        sess: RelaySession | None = None
        # Pings continue, but a late pong is no error here: it waits behind the data of a slow
        # peer. The idle timeout below detects a dead leg.
        conn.ping_timeout = None
        try:
            async with asyncio.timeout(AUTH_TIMEOUT_S):
                raw = await conn.recv()
            sess, role = self._admit(raw)
            sess.legs[role] = conn
            if len(sess.legs) == 2:
                sess.last_activity = sess.started = self.clock()
                sess.both.set()
            remaining = self.limits.relay_token_lifetime_s - (self.clock() - sess.issued)
            try:
                async with asyncio.timeout(max(remaining, 0.0)):
                    await self._both_or_gone(sess, conn)
            except TimeoutError:
                await _send(conn, {"type": "error", "code": "peer_absent"})
                return
            await _send(conn, {"type": "relay_ready"})
            other = sess.legs["R" if role == "S" else "S"]
            try:
                async with asyncio.timeout(self.limits.relay_session_lifetime_s):
                    await self._pump(sess, conn, other)
            except ProtocolError:
                sess.outcome = "cut"
                raise
            except (SessionLimit, TimeoutError) as exc:
                sess.outcome = "cut"
                code = exc.code if isinstance(exc, SessionLimit) else "session_expired"
                error: dict[str, object] = {"type": "error", "code": code}
                await asyncio.gather(*(_send(leg, error) for leg in sess.legs.values()))
        except UnknownTokenError:
            code = WRONG_INSTANCE if self.limits.several_instances else "bad_relay_message"
            await _send(conn, {"type": "error", "code": code})
        except (ProtocolError, ValueError, RecursionError):
            await _send(conn, {"type": "error", "code": "bad_relay_message"})
        except TimeoutError:
            await _send(conn, {"type": "error", "code": "timeout"})
        except ConnectionClosed:
            pass
        finally:
            if sess is not None:
                sess.done.set()
                for leg in list(sess.legs.values()):
                    await close_ws(leg)  # either leg leaving closes both
                self._end(sess)
            await close_ws(conn)

    @staticmethod
    async def _both_or_gone(sess: RelaySession, conn: ServerConnection) -> None:
        """Wait for the other leg, but not after this one has left: that would block a slot."""
        waits = [asyncio.ensure_future(w) for w in (sess.both.wait(), conn.wait_closed())]
        try:
            await asyncio.wait(waits, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for wait in waits:
                wait.cancel()
        if not sess.both.is_set():
            raise ConnectionClosedError(None, None)

    def _end(self, sess: RelaySession) -> None:
        """Free the slot. Both legs come here; only the first one reports the session."""
        first = self._sessions.pop(sess.sid, None) is not None
        for tok in [t for t, (s, _) in self._tokens.items() if s is sess]:
            del self._tokens[tok]  # nobody can join a session that is over
        if first and self._on_end is not None and sess.both.is_set():
            seconds = self.clock() - sess.started
            self._on_end(SessionSummary(sess.outcome, sess.bytes_forwarded, seconds))

    def _admit(self, raw: str | bytes) -> tuple[RelaySession, str]:
        if not isinstance(raw, str) or len(raw) > 512:
            raise ProtocolError("relay auth must be a short text message")
        msg = json.loads(raw)
        if (
            not isinstance(msg, dict)
            or set(msg) != {"v", "type", "token"}
            or msg["v"] != SIGNAL_VERSION
            or msg["type"] != "relay_auth"
            or not isinstance(msg["token"], str)
        ):
            raise ProtocolError("bad relay auth")
        self._purge()
        entry = self._tokens.pop(msg["token"], None)  # single use
        if entry is None:
            raise UnknownTokenError("unknown or expired token")
        sess, role = entry
        if role in sess.legs or sess.done.is_set():
            raise ProtocolError("leg already joined")
        return sess, role

    async def _pump(self, sess: RelaySession, src: ServerConnection, dst: ServerConnection) -> None:
        """Forward binary frames src -> dst with backpressure, caps and an idle deadline.

        send() has the same deadline as recv(): if both peers stop reading, both directions wait
        in send() and nothing else would end the session.
        """
        while not sess.done.is_set():
            idle_left = self.limits.relay_idle_timeout_s - (self.clock() - sess.last_activity)
            if idle_left <= 0:
                raise SessionLimit("idle_timeout")
            try:
                async with asyncio.timeout(idle_left):
                    msg = await src.recv()
            except TimeoutError:
                continue  # re-check: the other direction may have been active
            if isinstance(msg, str):
                raise ProtocolError("text after relay admission")
            body = decode_frame(msg)  # exact internal length and type-size consistency
            if body[0] == MsgType.TRANSFER_RESULT and sess.outcome == "stopped":
                sess.outcome = "finished"  # the type is visible; what it says is encrypted
            sess.bytes_forwarded += len(msg)
            if sess.bytes_forwarded > self.limits.relay_byte_cap:
                raise SessionLimit("byte_cap")
            sess.last_activity = self.clock()
            try:
                async with asyncio.timeout(self.limits.relay_idle_timeout_s):
                    await dst.send(msg)  # awaits the write buffer draining: backpressure
            except TimeoutError:
                raise SessionLimit("idle_timeout") from None


async def _send(conn: ServerConnection, payload: dict[str, object]) -> None:
    text = json.dumps({"v": SIGNAL_VERSION, **payload}, separators=(",", ":"))
    # Best effort: a stalled leg must not keep the relay slot.
    with contextlib.suppress(ConnectionClosed, TimeoutError):
        async with asyncio.timeout(CLOSE_TIMEOUT_S):
            await conn.send(text)
