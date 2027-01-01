"""The service as an ASGI application, in a real ASGI server."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import random
import re
from pathlib import Path

import pytest
import uvicorn
from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed, InvalidStatus

from pyvault.config import (
    DEMO_SECRET_ENV,
    MAX_SIGNAL_MESSAGE,
    ROOM_UNPAIRED_LIFETIME_S,
    ServerLimits,
)
from pyvault.exceptions import (
    ConnectivityError,
    DeclinedError,
    PyVaultError,
    UsageError,
    WrongInstanceError,
)
from pyvault.file_manager import SourceFile
from pyvault.peer_transfer import receive_file, send_file
from pyvault.signaling_server import dumps
from pyvault.transport import RelayTransport, host_session, join_session
from pyvault.vercel_app import (
    HOST_VARIABLES,
    VERCEL_LIMITS,
    AsgiConnection,
    Service,
    create_app,
)

SECRET = "correct horse battery staple"  # noqa: S105
SITE = "https://site.example"


def quiet(_: object) -> None:
    pass


@pytest.fixture
async def site():
    service = Service(SECRET, {SITE}, ServerLimits(max_join_per_window=3, max_connections=5))
    config = uvicorn.Config(service, "127.0.0.1", 0, log_level="warning")
    server = uvicorn.Server(config)
    task = asyncio.ensure_future(server.serve())
    while not server.started:
        await asyncio.sleep(0.01)
    port = server.servers[0].sockets[0].getsockname()[1]
    yield service, f"ws://127.0.0.1:{port}"
    server.should_exit = True
    await task


async def transfer(url: str, path: Path, out: Path, approve: bool):
    room = asyncio.get_running_loop().create_future()
    codes: list[str] = []

    async def sender():
        link = await host_session(url, "auto", "127.0.0.1", None, SECRET, quiet, room.set_result)
        return await send_file(link, SourceFile(path), ask)

    async def receiver():
        link = await join_session(url, await room, "auto", [], SECRET, quiet)
        return await receive_file(link, out, ask)

    async def ask(code: str) -> bool:
        codes.append(code)
        return approve

    results = await asyncio.gather(sender(), receiver(), return_exceptions=True)
    assert len(codes) == 2 and codes[0] == codes[1]
    return results


@pytest.mark.parametrize("size", [0, 65_537, 5 * 2**20])
async def test_transfer(site, tmp_path: Path, size: int) -> None:
    service, url = site
    (out := tmp_path / "out").mkdir()
    (path := tmp_path / "a.bin").write_bytes(os.urandom(size))
    sent, received = await transfer(url, path, out, approve=True)
    digest = hashlib.sha256((out / "a.bin").read_bytes()).hexdigest()
    assert sent.sha256 == received.sha256 == digest
    for _ in range(100):
        if not service.active:
            break
        await asyncio.sleep(0.02)
    assert service.active == service.relay.active_sessions == len(service.rendezvous.rooms) == 0


async def test_refusal(site, tmp_path: Path) -> None:
    (out := tmp_path / "out").mkdir()
    (path := tmp_path / "a.bin").write_bytes(b"x")
    for result in await transfer(site[1], path, out, approve=False):
        assert isinstance(result, DeclinedError)
    assert list(out.iterdir()) == []


async def ask_room(url: str, **extra: str) -> dict[str, object]:
    async with connect(url + "/signal", additional_headers=extra) as ws:
        await ws.send(dumps("join", room="000000", caps=["relay"], access=SECRET))
        return json.loads(await ws.recv())


async def test_admission(site) -> None:
    _, url = site
    with pytest.raises(PyVaultError, match="access_denied"):
        await join_session(url, "000000", "auto", [], "a wrong secret of enough length", quiet)
    for headers in ({"Origin": "https://evil.example"}, {"Origin": "null"}):
        with pytest.raises(InvalidStatus):
            await ask_room(url, **headers)
    with pytest.raises(InvalidStatus):
        async with connect(url + "/other"):
            pass
    assert (await ask_room(url, Origin=SITE))["code"] == "room_unavailable"
    for _ in range(3):
        last = await ask_room(url, **{"X-Real-IP": "203.0.113.1"})
    assert last["code"] == "room_unavailable"
    assert (await ask_room(url, **{"X-Real-IP": "203.0.113.1"}))["code"] == "rate_limited"
    assert (await ask_room(url, **{"X-Real-IP": "203.0.113.2"}))["code"] == "room_unavailable"


async def test_limits(site) -> None:
    service, url = site
    async with connect(url + "/signal") as ws:
        await ws.send("x" * (MAX_SIGNAL_MESSAGE + 1))
        with pytest.raises(ConnectionClosed):
            while True:
                await ws.recv()
    waiting = [await connect(url + "/signal") for _ in range(5)]
    with pytest.raises(InvalidStatus):
        await connect(url + "/signal")
    for ws in waiting:
        await ws.close()


async def test_pages(site) -> None:
    async def get(path: str, method: str = "GET") -> tuple[int, str, bytes]:
        reader, writer = await asyncio.open_connection("127.0.0.1", int(site[1].rsplit(":", 1)[1]))
        writer.write(f"{method} {path} HTTP/1.1\r\nHost: x\r\nConnection: close\r\n\r\n".encode())
        head, _, body = (await reader.read(1_000_000)).partition(b"\r\n\r\n")
        while more := await reader.read(1_000_000):
            body += more
        writer.close()
        return int(head.split()[1]), head.decode().lower(), body

    status, head, body = await get("/")
    assert status == 200 and b"PyVaultP2P" in body
    assert "content-security-policy: default-src 'none'" in head
    assert json.loads((await get("/api/info"))[2]) == {"access_required": True}
    for path in ("/../pyproject.toml", "/app.py", "/web/index.html", "/js/"):
        assert (await get(path))[0] == 404
    assert (await get("/", "POST"))[0] == 405
    assert (await get("/", "HEAD"))[2] == b""


def test_rooms_end_before_the_host_or_the_page_gives_up(monkeypatch) -> None:
    root = Path(__file__).parents[1]
    monkeypatch.setenv(DEMO_SECRET_ENV, "s" * 20)
    cut = json.loads((root / "vercel.json").read_text())["functions"]["app.py"]["maxDuration"]
    assert create_app().limits.room_lifetime_s <= cut - 10
    script = (root / "src/pyvault/web/js/pairing.js").read_text()
    wait = re.search(r"PAIRING_MS = ([\d_]+)", script)
    assert wait and int(wait[1]) / 1000 >= ROOM_UNPAIRED_LIFETIME_S + 5


@pytest.fixture
async def two_instances(monkeypatch):
    """What Vercel can do: each connection reaches one of two copies, which share nothing."""
    monkeypatch.setattr("pyvault.signaling_client.RETRY_DELAY_S", 0.01)
    monkeypatch.setattr("pyvault.transport.RETRY_DELAY_S", 0.01)
    copies = [Service(SECRET, {SITE}, VERCEL_LIMITS) for _ in range(2)]
    order = random.Random(7)  # noqa: S311 - a test that always takes the same way

    async def front(scope, receive, send):
        await order.choice(copies)(scope, receive, send)

    server = uvicorn.Server(uvicorn.Config(front, port=0, log_level="error", lifespan="off"))
    task = asyncio.ensure_future(server.serve())
    while not server.started:
        await asyncio.sleep(0.01)
    yield copies, f"ws://127.0.0.1:{server.servers[0].sockets[0].getsockname()[1]}"
    server.should_exit = True
    await task


async def test_two_people_on_two_instances_find_each_other(two_instances, tmp_path: Path) -> None:
    copies, url = two_instances
    (path := tmp_path / "a.bin").write_bytes(os.urandom(70_000))
    for i in range(6):
        (out := tmp_path / str(i)).mkdir()
        await transfer(url, path, out, approve=True)
        assert (out / "a.bin").read_bytes() == path.read_bytes()
        await until(lambda: not any(c.active or c.relay.active_sessions for c in copies))


async def test_a_wrong_code_still_ends_with_a_clear_answer(two_instances) -> None:
    assert (await ask_room(two_instances[1]))["code"] == "wrong_instance"
    for _ in range(8):  # typing mistakes must not end in "rate_limited"
        with pytest.raises(WrongInstanceError, match="room_unavailable"):
            await join_session(two_instances[1], "000000", "auto", [], SECRET, quiet)


async def test_an_unknown_relay_token_ends_too(two_instances) -> None:
    with pytest.raises(ConnectivityError, match="does not know"):
        await RelayTransport.open(two_instances[1], "x" * 43)


def test_it_does_not_start_without_a_secret(monkeypatch) -> None:
    for name in HOST_VARIABLES:
        monkeypatch.delenv(name, raising=False)
    for weak in ("", "short"):
        monkeypatch.setenv(DEMO_SECRET_ENV, weak)
        with pytest.raises(UsageError):
            create_app()
    monkeypatch.setenv(DEMO_SECRET_ENV, SECRET)
    monkeypatch.setenv("VERCEL_PROJECT_PRODUCTION_URL", "p2p.example")
    assert create_app().origins == {"https://p2p.example"}


async def until(condition) -> None:
    async with asyncio.timeout(2):
        while not condition():
            await asyncio.sleep(0.01)


async def test_one_visitor_cannot_take_every_connection(site) -> None:
    service, url = site
    service.limits = ServerLimits(max_connections=5, max_connections_per_address=2)

    def visit(address: str, path: str = "/signal"):
        return connect(url + path, additional_headers={"X-Real-IP": address})

    first, second = await visit("203.0.113.1"), await visit("203.0.113.1", "/relay")
    for path in ("/signal", "/relay"):
        with pytest.raises(InvalidStatus):
            await visit("203.0.113.1", path)
    other = await visit("203.0.113.2")
    await first.close()
    await until(lambda: service.active == 2)
    again = await visit("203.0.113.1")
    for ws in (second, other, again):
        await ws.close()
    await until(lambda: service.active == 0)


async def test_a_lonely_relay_leg_frees_its_slot(site) -> None:
    service, url = site
    tokens = service.relay.issue_pair()
    async with connect(url + "/relay") as ws:
        await ws.send(dumps("relay_auth", token=tokens[0]))
        await until(lambda: service.relay.outstanding_tokens == 1)
    await until(lambda: service.relay.active_sessions == service.relay.outstanding_tokens == 0)


async def test_a_host_error_ends_the_connection() -> None:
    async def receive():
        raise RuntimeError("the host lost the visitor")

    async def send(_):
        pass

    conn = AsgiConnection(receive, send, 100)
    with pytest.raises(ConnectionClosed):
        async with asyncio.timeout(1):
            await conn.recv()
