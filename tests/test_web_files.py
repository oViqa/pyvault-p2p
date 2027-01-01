"""The web client is served safely, and only when it was asked for."""

from __future__ import annotations

import asyncio
import json
import re
import shutil
import subprocess
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest
from typer.testing import CliRunner
from websockets.asyncio.client import connect
from websockets.exceptions import InvalidStatus

from pyvault.cli import app
from pyvault.config import ServerLimits
from pyvault.exceptions import FileSafetyError, UsageError
from pyvault.file_manager import check_name
from pyvault.relay import SessionSummary
from pyvault.signaling_client import SignalingClient
from pyvault.signaling_server import start_server
from pyvault.transport import host_session, join_session
from pyvault.web_files import Page, check_origin, load_pages

ORIGIN = "https://vault.example"
WEB_TESTS = Path(__file__).parent / "web"


@pytest.fixture
async def site() -> AsyncIterator[str]:
    server, _, _ = await start_server("127.0.0.1", 0, web_origins=[ORIGIN], pages=load_pages())
    yield f"127.0.0.1:{server.sockets[0].getsockname()[1]}"
    server.close()
    await server.wait_closed()


def _get(url: str) -> tuple[int, dict[str, str], bytes]:
    try:
        with urlopen(Request(url), timeout=5) as r:  # noqa: S310
            return r.status, {k.lower(): v for k, v in r.headers.items()}, r.read()
    except HTTPError as exc:
        return exc.code, {}, exc.read()


async def get(url: str) -> tuple[int, dict[str, str], bytes]:
    return await asyncio.to_thread(_get, url)


async def test_every_file_is_served_with_strict_headers(site: str) -> None:
    for path, page in load_pages().items():
        status, headers, body = await get(f"http://{site}{path}")
        assert (status, body) == (200, page().body), path
        policy = headers["content-security-policy"]
        assert "default-src 'none'" in policy and "script-src 'self';" in policy
        assert "unsafe" not in policy and "http" not in policy
        assert headers["x-content-type-options"] == "nosniff"
        assert headers["referrer-policy"] == "no-referrer"
        assert "server" not in headers
    assert (await get(f"http://{site}/js/ui.js"))[1]["content-type"].startswith("text/javascript")


async def test_only_listed_paths_exist(site: str) -> None:
    for path in (
        "/index.html",
        "/web_files.py",
        "/js/",
        "/js",
        "/../config.py",
        "/js/../../config.py",
        "/%2e%2e/config.py",
        "//etc/passwd",
        "/fonts/../index.html",
        "/.env",
    ):
        assert (await get(f"http://{site}{path}"))[0] == 404, path


async def test_no_page_without_the_option(live) -> None:
    base = live.url.replace("ws://", "http://")
    for path in ("/", "/js/ui.js", "/api/stats", "/api/info"):
        assert (await get(base + path))[0] == 404
    assert (await get(base + "/healthz"))[2] == b"ok\n"


@pytest.mark.parametrize("path", ["/signal", "/relay"])
async def test_only_the_exact_origin_may_connect(site: str, path: str) -> None:
    async with connect(f"ws://{site}{path}", origin=ORIGIN):
        pass
    async with connect(f"ws://{site}{path}"):  # the command line sends no Origin
        pass
    for bad in (
        "http://vault.example",
        "https://vault.example:8443",
        "https://vault.example.evil.example",
        "https://evil.example",
        "https://sub.vault.example",
        "null",
        "https://VAULT.example/",
    ):
        with pytest.raises(InvalidStatus) as caught:
            async with connect(f"ws://{site}{path}", origin=bad):
                pass
        assert caught.value.response.status_code == 403, bad


def test_origin_option_is_exact() -> None:
    assert check_origin(" https://Name.Example/ ") == "https://name.example"
    assert check_origin("https://name.example:443") == "https://name.example"
    assert check_origin("http://127.0.0.1:8765") == "http://127.0.0.1:8765"
    assert check_origin("http://[::1]:80") == "http://[::1]"
    for bad in (
        "",
        "*",
        "null",
        "https://*",
        "https://*.example",
        "name.example",
        "http://name.example",
        "http://192.168.1.2",
        "https://a.example/x",
        "https://a.example?x",
        "https://u@a.example",
        "https://a.example:99999",
        "ftp://a.example",
    ):
        with pytest.raises(UsageError):
            check_origin(bad)


def test_page_has_no_inline_code_and_no_html_sinks() -> None:
    pages = {path: page().body for path, page in load_pages().items()}
    html = pages["/"].decode()
    assert not re.search(r"\son\w+=|style=|<style|javascript:", html)
    assert all(re.search(r"\ssrc=", tag) for tag in re.findall(r"<script[^>]*>", html))
    for path, body in pages.items():
        if path.endswith((".js", ".html", ".css")):
            text = body.decode()
            # No other site is ever contacted, and nothing is kept in the browser.
            assert not re.search(r"https?://(?!www\.w3\.org)\w", text), path
            assert not re.search(
                r"innerHTML|outerHTML|insertAdjacent|document\.write|eval\(|new Function|"
                r"localStorage|sessionStorage|indexedDB|document\.cookie",
                text,
            ), path
            for used in re.findall(
                r'(?:href|src)="(/[^"]*)"|from "\./([^"]+)"|url\((/[^)]+)\)', text
            ):
                target = used[0] or used[2] or f"/js/{used[1]}"
                assert target in pages, f"{path} uses {target}"


def test_names_match_the_browser_rules() -> None:
    names = json.loads((WEB_TESTS / "names.json").read_text("utf-8"))
    for name in names["accepted"]:
        assert check_name(name) == name
    for name in names["refused"]:
        with pytest.raises(FileSafetyError):
            check_name(name)


@pytest.mark.skipif(shutil.which("node") is None, reason="Node.js is not installed")
def test_javascript_suite() -> None:
    files = sorted(str(p) for p in WEB_TESTS.glob("*.test.mjs"))
    assert files
    done = subprocess.run(["node", "--test", *files], capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stdout[-4000:]


# ---------------------------------------------------------------- command line


def test_options_that_make_no_sense_are_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("PYVAULT_MONGO_URI", raising=False)
    for args in (
        ["--stats"],
        ["--web-origin", ORIGIN],
        ["--web", "--web-origin", "http://name.example"],
        ["--web", "--stats"],  # no database address
    ):
        assert CliRunner().invoke(app, ["serve", *args]).exit_code == 2, args


# ---------------------------------------------------------------- what the relay reports


async def _relay_pair(url: str):
    quiet: Callable[[str], None] = lambda _: None  # noqa: E731
    room: asyncio.Future[str] = asyncio.get_running_loop().create_future()
    host = asyncio.ensure_future(
        host_session(url, "relay", "127.0.0.1", None, None, quiet, room.set_result)
    )
    joined = await join_session(url, await room, "relay", [], None, quiet)
    return await host, joined


async def test_session_summaries() -> None:
    ended: list[SessionSummary] = []
    limits = ServerLimits(relay_byte_cap=100)
    server, _, _ = await start_server("127.0.0.1", 0, limits, on_session_end=ended.append)
    url = f"ws://127.0.0.1:{server.sockets[0].getsockname()[1]}"

    async def run(bodies: list[bytes], leave: bool) -> str:
        a, b = await _relay_pair(url)
        for body in bodies:
            await a.send_frame(body)
        if leave:
            for _ in bodies:
                await b.receive_frame(5)
            await a.close()
        for _ in range(200):
            if ended:
                break
            await asyncio.sleep(0.01)
        await asyncio.gather(a.close(), b.close())
        await asyncio.sleep(0.05)
        assert len(ended) == 1  # once per session, not once per side
        return ended.pop().outcome

    commit, result = b"\x08" + bytes(32), b"\x06" + bytes(30)
    assert await run([commit], True) == "stopped"
    assert await run([commit, result], True) == "finished"
    assert await run([commit] * 4, False) == "cut"  # over the byte cap
    async with SignalingClient(url) as alone:  # a room that nobody joined is not a session
        await alone.register(["relay"], [])
    assert ended == []
    server.close()
    await server.wait_closed()


def test_pages_are_small_enough_for_the_write_limit() -> None:
    page = load_pages()["/"]()
    assert isinstance(page, Page) and len(page.body) < 131_072
