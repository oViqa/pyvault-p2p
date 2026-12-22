"""Client side of signaling v1. Carries only pairing data, capabilities, candidates and tokens."""

from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass
from types import TracebackType
from typing import Any, Literal
from urllib.parse import urlsplit

from websockets.asyncio.client import ClientConnection, connect
from websockets.exceptions import ConnectionClosed, InvalidHandshake, InvalidURI

from .config import MAX_SIGNAL_MESSAGE, PAIRING_WAIT_S, SIGNAL_PATH, SIGNAL_VERSION
from .exceptions import SignalingError, UsageError
from .signaling_server import BadMessage, parse_signal

SERVER_MESSAGES: dict[str, tuple[set[str], set[str]]] = {
    "registered": ({"room", "expires_in"}, set()),
    "paired": ({"peer_caps", "relay_token"}, {"candidates"}),
    "path": ({"path"}, set()),
    "leave": (set(), set()),
    "error": ({"code"}, set()),
}


@dataclass(frozen=True)
class PairInfo:
    peer_caps: list[str]
    relay_token: str | None
    candidates: list[dict[str, Any]]


def is_loopback_url(url: str) -> bool:
    return urlsplit(url).hostname in ("127.0.0.1", "localhost", "::1")


def proxy_setting(url: str) -> Literal[True] | None:
    """Never send loopback traffic through an environment proxy; otherwise honour it."""
    return None if is_loopback_url(url) else True


def ws_url(base: str, path: str) -> str:
    base = base.rstrip("/")
    if not base.startswith(("ws://", "wss://")):
        raise SignalingError("server URL must start with ws:// or wss://")
    return base + path


def url_is_cleartext(url: str) -> bool:
    """True when anything sent to this URL could be read on the network."""
    return not url.startswith("wss://") and not is_loopback_url(url)


class SignalingClient:
    """One signaling connection. Use as ``async with SignalingClient(url) as sig:``."""

    def __init__(self, server: str, access: str | None = None, open_timeout: float = 10.0):
        self.url = ws_url(server, SIGNAL_PATH)
        if access is not None and url_is_cleartext(self.url):
            raise UsageError("the access secret is only sent over wss:// (or to this computer)")
        self.access = access
        self.open_timeout = open_timeout
        self._ws: ClientConnection | None = None

    async def __aenter__(self) -> SignalingClient:
        try:
            self._ws = await connect(
                self.url,
                compression=None,
                max_size=MAX_SIGNAL_MESSAGE,
                open_timeout=self.open_timeout,
                proxy=proxy_setting(self.url),
            )
        except (OSError, InvalidHandshake, InvalidURI, TimeoutError) as exc:
            raise SignalingError(f"cannot reach rendezvous service ({type(exc).__name__})") from exc
        return self

    async def __aexit__(
        self,
        et: type[BaseException] | None,
        e: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        if self._ws is not None:
            await self._ws.close()

    @property
    def ws(self) -> ClientConnection:
        if self._ws is None:
            raise SignalingError("not connected")
        return self._ws

    async def _send(self, mtype: str, **fields: Any) -> None:
        if self.access is not None and mtype in ("register", "join"):
            fields["access"] = self.access
        payload = {"v": SIGNAL_VERSION, "type": mtype, **fields}
        try:
            await self.ws.send(json.dumps(payload, separators=(",", ":")))
        except ConnectionClosed as exc:
            raise SignalingError("rendezvous connection closed") from exc

    async def _recv(self, timeout: float) -> dict[str, Any]:
        try:
            async with asyncio.timeout(timeout):
                raw = await self.ws.recv()
            msg = parse_signal(raw, SERVER_MESSAGES)
        except TimeoutError as exc:
            raise SignalingError("timed out waiting for the rendezvous service") from exc
        except ConnectionClosed as exc:
            raise SignalingError("rendezvous connection closed") from exc
        except BadMessage as exc:
            raise SignalingError("malformed message from rendezvous service") from exc
        if msg["type"] == "error":
            code = msg["code"] if isinstance(msg["code"], str) else "error"
            raise SignalingError(f"rendezvous refused: {code[:40]}")
        return msg

    async def register(self, caps: list[str], candidates: list[dict[str, Any]]) -> str:
        await self._send("register", caps=caps, candidates=candidates)
        msg = await self._recv(10.0)
        room = msg.get("room")
        if msg["type"] != "registered" or not isinstance(room, str) or len(room) != 6:
            raise SignalingError("unexpected rendezvous reply")
        return room

    async def wait_paired(self, timeout: float = PAIRING_WAIT_S + 5) -> PairInfo:
        msg = await self._recv(timeout)
        if msg["type"] != "paired":
            raise SignalingError("unexpected rendezvous reply")
        return _pair_info(msg)

    async def join(self, room: str, caps: list[str]) -> PairInfo:
        await self._send("join", room=room, caps=caps)
        msg = await self._recv(10.0)
        if msg["type"] != "paired":
            raise SignalingError("unexpected rendezvous reply")
        return _pair_info(msg)

    async def send_path(self, path: str) -> None:
        await self._send("path", path=path)

    async def wait_path(self, timeout: float) -> str:
        msg = await self._recv(timeout)
        if msg["type"] != "path" or msg["path"] not in ("direct", "relay"):
            raise SignalingError("peer left before choosing a path")
        return str(msg["path"])

    async def leave(self) -> None:
        try:
            await self._send("leave")
        except SignalingError:
            pass


def _pair_info(msg: dict[str, Any]) -> PairInfo:
    caps, token, cands = msg["peer_caps"], msg["relay_token"], msg.get("candidates", [])
    if not isinstance(caps, list) or not all(isinstance(c, str) for c in caps):
        raise SignalingError("malformed pairing message")
    if token is not None and not isinstance(token, str):
        raise SignalingError("malformed pairing message")
    if not isinstance(cands, list):
        raise SignalingError("malformed pairing message")
    return PairInfo(list(caps), token, list(cands))
