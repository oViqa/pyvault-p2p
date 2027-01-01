from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass

import pytest

from pyvault.config import ServerLimits
from pyvault.relay import RelayRegistry
from pyvault.signaling_server import Rendezvous, start_server


@dataclass
class LiveServer:
    url: str
    rendezvous: Rendezvous
    relay: RelayRegistry


@pytest.fixture
async def make_server() -> AsyncIterator[Callable[..., object]]:
    servers = []

    async def _make(
        limits: ServerLimits | None = None,
        secret: str | None = None,
        client_ip_header: str | None = None,
    ) -> LiveServer:
        server, rv, rl = await start_server(
            "127.0.0.1", 0, limits, secret, client_ip_header=client_ip_header
        )
        servers.append(server)
        port = server.sockets[0].getsockname()[1]
        return LiveServer(f"ws://127.0.0.1:{port}", rv, rl)

    yield _make
    for s in servers:
        s.close()
        await s.wait_closed()


@pytest.fixture
async def live(make_server: Callable[..., object]) -> AsyncIterator[LiveServer]:
    yield await make_server()  # type: ignore[misc]
