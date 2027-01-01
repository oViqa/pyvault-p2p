"""A real Chrome against the real service and the Python engine. Skipped without Chrome.

Chrome is driven through its own debugging protocol with the WebSocket library we already have.
The test reads both safety codes and compares them, as two people would.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import os
import shutil
import subprocess
from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from typing import Any

import pytest
from websockets.asyncio.client import connect

from pyvault.config import ServerLimits
from pyvault.exceptions import DeclinedError, FileSafetyError, PyVaultError
from pyvault.file_manager import SourceFile
from pyvault.peer_transfer import receive_file, send_file
from pyvault.signaling_server import start_server
from pyvault.transport import host_session, join_session
from pyvault.web_files import Page, load_pages

pytestmark = pytest.mark.browser
CHROME = next(
    (p for n in ("google-chrome", "chromium", "chromium-browser") if (p := shutil.which(n))), None
)
MIB = 2**20
SIZES = [0, 1, 65_535, 65_536, 65_537, 5 * MIB]


@pytest.fixture(scope="module")
def chrome(tmp_path_factory: pytest.TempPathFactory) -> Iterator[str]:
    if CHROME is None:
        pytest.skip("Chrome is not installed")
    folder = tmp_path_factory.mktemp("chrome")
    process = subprocess.Popen(
        [CHROME, "--headless=new", "--remote-debugging-port=0", f"--user-data-dir={folder}"]
        + ["--no-first-run", "about:blank"],
        stderr=subprocess.PIPE,
        text=True,
    )
    assert process.stderr is not None
    address = ""
    for line in process.stderr:
        if "ws://" in line:
            address = line[line.index("ws://") :].strip()
            break
    yield address
    process.terminate()
    process.wait(20)


class Tab:
    def __init__(self, browser: Browser, session: str, target: str) -> None:
        self.browser, self.session, self.target = browser, session, target

    async def call(self, method: str, **params: Any) -> Any:
        return await self.browser.call(method, self.session, **params)

    async def js(self, code: str) -> Any:
        reply = await self.call(
            "Runtime.evaluate", expression=code, awaitPromise=True, returnByValue=True
        )
        assert "exceptionDetails" not in reply, reply
        return reply["result"].get("value")

    async def wait(self, view: str, timeout: float = 20) -> None:
        shown = "document.querySelector('.view:not([hidden]):not(.leaving)')?.dataset.view"
        for _ in range(int(timeout / 0.03)):
            if (now := await self.js(shown)) == view:
                return
            if now == "failed":
                break
            await asyncio.sleep(0.03)
        raise AssertionError(f"expected {view}, got {now}: {await self.text('failed-title')}")

    async def text(self, name: str) -> str:
        return str(await self.js(f"document.getElementById('{name}').textContent"))

    async def click(self, name: str) -> None:
        enabled = f"!document.getElementById('{name}').disabled"
        while not await self.js(enabled):
            await asyncio.sleep(0.03)
        await self.js(f"document.getElementById('{name}').click()")

    async def choose(self, path: Path) -> None:
        root = (await self.call("DOM.getDocument"))["root"]["nodeId"]
        node = await self.call("DOM.querySelector", nodeId=root, selector="#picker")
        await self.call("DOM.setFileInputFiles", nodeId=node["nodeId"], files=[str(path)])

    async def host(self, path: Path) -> str:
        await self.choose(path)
        await self.wait("file")
        await self.click("create-room")
        await self.wait("room")
        return (await self.text("room-code")).replace("-", "")

    async def join(self, code: str) -> None:
        await self.wait("home")
        await self.click("go-receive")
        await self.js(f"document.getElementById('room-input').value = '{code}'")
        await self.js("document.getElementById('join-form').requestSubmit()")

    async def code(self) -> str:
        """Receiver: the code to read aloud."""
        await self.wait("safety")
        return await self.text("safety-code")

    async def type_code(self, code: str) -> None:
        """Sender: what the other person read aloud."""
        await self.wait("safety")
        assert code not in await self.js("document.body.innerText")  # never shown to the sender
        await self.js(f"document.getElementById('safety-input').value = '{code}'")
        await self.click("sas-yes")


class Browser:
    def __init__(self, ws: Any, url: str, folder: Path) -> None:
        self.ws, self.url, self.folder = ws, url, folder
        self.pending: dict[int, asyncio.Future[Any]] = {}
        self.errors: list[str] = []
        self.contexts: list[str] = []
        self.reader = asyncio.create_task(self._read())

    async def _read(self) -> None:
        async for raw in self.ws:
            msg = json.loads(raw)
            if "id" in msg:
                self.pending.pop(msg["id"]).set_result(msg)
            elif msg["method"] == "Runtime.exceptionThrown" or (
                msg["method"] == "Log.entryAdded" and msg["params"]["entry"]["level"] == "error"
            ):
                self.errors.append(raw[:600])

    async def call(self, method: str, session: str | None = None, **params: Any) -> Any:
        number = len(self.pending) + getattr(self, "count", 0) + 1
        self.count = number
        self.pending[number] = asyncio.get_running_loop().create_future()
        msg: dict[str, Any] = {"id": number, "method": method, "params": params}
        if session:
            msg["sessionId"] = session
        future = self.pending[number]
        await self.ws.send(json.dumps(msg))
        reply = await asyncio.wait_for(future, 30)
        assert "error" not in reply, (method, reply)
        return reply["result"]

    async def tab(self) -> Tab:
        # A context of its own is like another person's browser: nothing is shared.
        context = (await self.call("Target.createBrowserContext"))["browserContextId"]
        self.contexts.append(context)
        await self.call(
            "Browser.setDownloadBehavior",
            behavior="allow",
            browserContextId=context,
            downloadPath=str(self.folder),
        )
        target = (
            await self.call(
                "Target.createTarget", url="about:blank", browserContextId=context, newWindow=True
            )
        )["targetId"]
        session = (await self.call("Target.attachToTarget", targetId=target, flatten=True))[
            "sessionId"
        ]
        tab = Tab(self, session, target)
        for domain in ("Page", "Runtime", "Log"):
            await tab.call(f"{domain}.enable")
        await tab.call("Page.navigate", url=self.url)
        while not await tab.js("document.readyState === 'complete' && !!window.isSecureContext"):
            await asyncio.sleep(0.03)
        return tab

    async def close(self) -> None:
        for context in self.contexts:
            await self.call("Target.disposeBrowserContext", browserContextId=context)
        self.reader.cancel()


@pytest.fixture
async def browser(chrome: str, tmp_path: Path) -> AsyncIterator[Browser]:
    with contextlib.suppress(FileExistsError):
        (tmp_path / "downloads").mkdir()
    info = Page("application/json", b'{"access_required":false}')
    off = Page("application/json", b'{"status":"off"}')
    pages = load_pages() | {"/api/info": lambda: info, "/api/stats": lambda: off}
    origins: list[str] = []
    server = None
    for port in range(18_700, 18_800):  # the origin must be known before the service starts
        with contextlib.suppress(OSError):
            origins = [f"http://127.0.0.1:{port}"]
            limits = ServerLimits(max_register_per_window=99, max_join_per_window=99)
            server, _, _ = await start_server(
                "127.0.0.1", port, limits, web_origins=origins, pages=pages
            )
            break
    assert server is not None
    async with connect(chrome, max_size=None) as ws:
        b = Browser(ws, origins[0] + "/", tmp_path / "downloads")
        yield b
        await b.close()
        assert b.errors == []  # no script error and nothing blocked by our own policy
    server.close()
    await server.wait_closed()


def make(tmp_path: Path, size: int, name: str = "démo file.bin") -> tuple[Path, str]:
    path = tmp_path / name
    data = os.urandom(size)
    path.write_bytes(data)
    return path, hashlib.sha256(data).hexdigest()


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


async def saved(browser: Browser, name: str) -> Path:
    path = browser.folder / name
    for _ in range(400):
        if path.exists():
            return path
        await asyncio.sleep(0.02)
    raise AssertionError(f"not saved: {list(browser.folder.iterdir())}")


def server_of(browser: Browser) -> str:
    return browser.url.replace("http", "ws").rstrip("/")


def quiet(_: object) -> None:
    pass


class Person:
    """Answers the Python side's question after the test compared the codes."""

    def __init__(self) -> None:
        loop = asyncio.get_running_loop()
        self.seen: asyncio.Future[str] = loop.create_future()
        self.answer: asyncio.Future[bool] = loop.create_future()

    async def ask(self, code: str) -> bool:
        self.seen.set_result(code)
        return await self.answer


async def python_receives(browser: Browser, code: str, out: Path, person: Person):
    link = await join_session(server_of(browser), code, "auto", [], None, quiet)
    return await receive_file(link, out, person.ask)


async def python_sends(browser: Browser, path: Path, room: Any, person: Person):
    link = await host_session(
        server_of(browser), "auto", "127.0.0.1", None, None, quiet, room.set_result
    )
    return await send_file(link, SourceFile(path), person.ask)


@pytest.mark.parametrize("size", [*SIZES, 50 * MIB])
async def test_browser_to_browser(browser: Browser, tmp_path: Path, size: int) -> None:
    path, sha = make(tmp_path, size)
    a, b = await browser.tab(), await browser.tab()
    await b.join(await a.host(path))
    await asyncio.gather(a.type_code(await b.code()), b.click("sas-yes"))
    await asyncio.gather(a.wait("done", 50), b.wait("done", 50))
    assert await a.text("digest") == await b.text("digest") == sha
    await b.click("save")
    assert digest(await saved(browser, path.name)) == sha


@pytest.mark.parametrize("size", SIZES)
async def test_browser_to_python(browser: Browser, tmp_path: Path, size: int) -> None:
    path, sha = make(tmp_path, size)
    (out := tmp_path / "out").mkdir()
    a, person = await browser.tab(), Person()
    job = asyncio.ensure_future(python_receives(browser, await a.host(path), out, person))
    await a.type_code(await person.seen)
    person.answer.set_result(True)
    await a.wait("done")
    result = await job
    assert (result.sha256, digest(result.path), result.path.name) == (sha, sha, path.name)


@pytest.mark.parametrize("size", SIZES)
async def test_python_to_browser(browser: Browser, tmp_path: Path, size: int) -> None:
    path, sha = make(tmp_path, size)
    b, person = await browser.tab(), Person()
    room = asyncio.get_running_loop().create_future()
    job = asyncio.ensure_future(python_sends(browser, path, room, person))
    await b.join(await room)
    assert await b.code() == await person.seen
    await b.click("sas-yes")
    person.answer.set_result(True)
    await b.wait("done")
    assert (await job).sha256 == sha
    await b.click("save")
    assert digest(await saved(browser, path.name)) == sha


async def test_refusal_in_the_browser(browser: Browser, tmp_path: Path) -> None:
    (out := tmp_path / "out").mkdir()
    a, person = await browser.tab(), Person()
    path, _ = make(tmp_path, 10)
    job = asyncio.ensure_future(python_receives(browser, await a.host(path), out, person))
    await a.wait("safety")
    await person.seen
    await a.click("sas-no")
    await a.wait("failed")
    with pytest.raises(DeclinedError):
        await job
    assert list(out.iterdir()) == []


async def test_a_wrong_safety_code_never_sends(browser: Browser, tmp_path: Path) -> None:
    (out := tmp_path / "out").mkdir()
    a, person = await browser.tab(), Person()
    path, _ = make(tmp_path, 10)
    job = asyncio.ensure_future(python_receives(browser, await a.host(path), out, person))
    digits = (await person.seen).replace(" ", "")
    person.answer.set_result(True)  # as an attacker in the middle would answer
    wrong = f"{(int(digits) + 1) % 10**6:06d}"
    await a.type_code("12")
    assert "six digits" in await a.text("safety-error")
    for _ in range(2):
        await a.type_code(wrong)
        assert "isn’t the code" in await a.text("safety-error")
    await a.type_code(wrong)
    await a.wait("failed")
    assert await a.text("failed-title") == "You stopped it"
    with pytest.raises(DeclinedError):
        await job
    assert list(out.iterdir()) == []


async def test_a_program_comes_with_a_warning(browser: Browser, tmp_path: Path) -> None:
    b, person = await browser.tab(), Person()
    room = asyncio.get_running_loop().create_future()
    path, _ = make(tmp_path, 10, "facture.pdf.exe")
    job = asyncio.ensure_future(python_sends(browser, path, room, person))
    await b.join(await room)
    await b.code()
    await b.click("sas-yes")
    person.answer.set_result(True)
    await b.wait("done")
    await job
    assert "can run programs" in await b.text("done-warning")


async def test_refusal_by_the_other_side(browser: Browser, tmp_path: Path) -> None:
    b, person = await browser.tab(), Person()
    room = asyncio.get_running_loop().create_future()
    job = asyncio.ensure_future(python_sends(browser, make(tmp_path, 10)[0], room, person))
    await b.join(await room)
    await b.code()
    await b.click("sas-yes")
    person.answer.set_result(False)
    await b.wait("failed")
    assert await b.text("failed-title") == "They stopped it"
    with pytest.raises(DeclinedError):
        await job


async def test_too_large_files(browser: Browser, tmp_path: Path) -> None:
    path, _ = make(tmp_path, 50 * MIB + 1)
    a, b, person = await browser.tab(), await browser.tab(), Person()
    await a.choose(path)  # refused before anything is sent
    await a.wait("failed")
    assert await a.text("failed-title") == "This file is too large"
    room = asyncio.get_running_loop().create_future()
    job = asyncio.ensure_future(python_sends(browser, path, room, person))
    await b.join(await room)
    await b.code()
    await b.click("sas-yes")
    person.answer.set_result(True)
    with pytest.raises(FileSafetyError):  # the command line is told why
        await job
    await b.wait("failed")
    assert await b.text("failed-title") == "This file is too large"


@pytest.mark.parametrize("how", ["cancel", "close"])
async def test_browser_leaves_during_a_transfer(browser: Browser, tmp_path: Path, how: str) -> None:
    (out := tmp_path / "out").mkdir()
    a, person = await browser.tab(), Person()
    reached = asyncio.Event()
    path, _ = make(tmp_path, 40 * MIB)
    code = await a.host(path)
    link = await join_session(server_of(browser), code, "auto", [], None, quiet)
    job = asyncio.ensure_future(
        receive_file(link, out, person.ask, lambda done, _: done > MIB and reached.set())
    )
    await a.type_code(await person.seen)
    person.answer.set_result(True)
    await asyncio.wait_for(reached.wait(), 20)
    if how == "cancel":
        await a.click("leave")
        await a.wait("failed")
        assert await a.text("failed-title") == "Cancelled"
    else:
        await browser.call("Target.closeTarget", targetId=a.target)
    with pytest.raises(PyVaultError):
        await asyncio.wait_for(job, 20)
    assert list(out.iterdir()) == []  # no finished file and no .part file


async def test_wrong_room(browser: Browser) -> None:
    b = await browser.tab()
    await b.join("12")
    assert "six digits" in await b.text("join-error")
    await b.js("document.getElementById('room-input').value = '000000'")
    await b.js("document.getElementById('join-form').requestSubmit()")
    await b.wait("failed")
    assert await b.text("failed-title") == "That room isn’t open"


async def test_an_early_enter_key_does_not_approve(browser: Browser, tmp_path: Path) -> None:
    b, person = await browser.tab(), Person()
    room = asyncio.get_running_loop().create_future()
    job = asyncio.ensure_future(python_sends(browser, make(tmp_path, 10)[0], room, person))
    await b.join(await room)
    await b.code()
    for _ in range(5):
        for kind in ("keyDown", "keyUp"):
            await b.call("Input.dispatchKeyEvent", type=kind, key="Enter", code="Enter", text="\r")
    assert await b.js("document.activeElement.tagName") == "H2"
    await b.wait("safety")
    person.answer.set_result(False)
    with pytest.raises(DeclinedError):
        await job


async def until(tab: Tab, condition: str, timeout: float = 15) -> None:
    for _ in range(int(timeout / 0.05)):
        if await tab.js(condition):
            return
        await asyncio.sleep(0.05)
    raise AssertionError(f"never true: {condition}")


DASHBOARD_HIDDEN = "document.getElementById('dash-wrap').inert"
SETTLED = "document.getElementById('dash').style.transform === 'none'"


async def test_the_film_leads_to_the_dashboard(browser: Browser, tmp_path: Path) -> None:
    a = await browser.tab()
    size = {"width": 1280, "height": 800, "deviceScaleFactor": 1, "mobile": False}
    await a.call("Emulation.setDeviceMetricsOverride", **size)
    await until(a, DASHBOARD_HIDDEN)  # not reachable by keyboard while it cannot be seen
    await a.js("document.querySelector('[data-go=room]').click()")
    await until(a, "document.getElementById('room').style.visibility === 'visible'")
    await until(a, "document.querySelector('#room h2').textContent === 'One room.Two browsers.'")
    await a.click("go-receive")
    await until(a, f"{SETTLED} && !{DASHBOARD_HIDDEN}")
    assert await a.js("document.activeElement.id") == "room-input"
    await a.js("scrollTo(0, 0)")
    await until(a, DASHBOARD_HIDDEN)
    # A chosen file opens the dashboard, and the page cannot scroll away from it.
    await a.choose(make(tmp_path, 10)[0])
    await a.wait("file")
    await until(a, SETTLED)
    assert await a.js("getComputedStyle(document.documentElement).overflowY") == "hidden"
    await a.click("leave")
    await a.wait("home")
    assert await a.js("getComputedStyle(document.documentElement).overflowY") != "hidden"


async def test_menu_and_account_dialog(browser: Browser) -> None:
    a = await browser.tab()
    for name in ("names", "trust", "home"):
        await a.js(f"document.querySelector('[data-tab={name}]').click()")
        await a.wait(name)
    await a.click("go-account")
    assert await a.js("document.getElementById('account').open")
    # There are no accounts: the page must never ask for an email or a password for one.
    assert await a.js("document.querySelectorAll('#account input').length") == 0


async def test_less_motion_is_a_plain_page(browser: Browser) -> None:
    a = await browser.tab()
    size = {"width": 1280, "height": 800, "deviceScaleFactor": 1, "mobile": False}
    await a.call("Emulation.setDeviceMetricsOverride", **size)
    reduce = [{"name": "prefers-reduced-motion", "value": "reduce"}]
    await a.call("Emulation.setEmulatedMedia", features=reduce)
    await until(a, "document.documentElement.classList.contains('still')")
    assert "Say it out loud." in await a.js("document.getElementById('safety').innerText")
    assert await a.js("getComputedStyle(document.getElementById('dash-wrap')).opacity") == "1"
    assert not await a.js(DASHBOARD_HIDDEN)
    assert await a.js("document.getAnimations().length") == 0


async def test_nothing_overlaps_before_the_script_runs(browser: Browser) -> None:
    a = await browser.tab()
    shown = (
        "[...document.querySelectorAll('.block, #dash-wrap')]"
        ".filter((e) => getComputedStyle(e).visibility === 'visible').map((e) => e.id).join()"
    )
    await until(a, shown + " === 'hero'")
    await until(a, "getComputedStyle(document.getElementById('nav')).opacity === '1'")
    await a.call("Network.enable")
    await a.call("Network.setBlockedURLs", urls=["*/js/*"])  # as on a slow connection
    await a.js("window.old = true")
    await a.call("Page.reload", ignoreCache=True)
    await until(a, "!window.old && document.readyState === 'complete'")
    assert await a.js(shown) == ""


FAILED = "!document.querySelector('[data-view=failed]').hidden"


async def test_a_double_click_starts_one_session(browser: Browser, tmp_path: Path) -> None:
    a, b = await browser.tab(), await browser.tab()
    count = "{const W = WebSocket; window.opened = 0; window.WebSocket = class extends W {"
    for tab in (a, b):
        await tab.js(count + "constructor(u) { super(u); window.opened++; }}}")
    await a.choose(make(tmp_path, 10)[0])
    await a.wait("file")
    await a.js("for (const _ of [1, 2]) document.getElementById('create-room').click()")
    await a.wait("room")
    await b.wait("home")
    code = (await a.text("room-code")).replace("-", "")
    await b.js(f"document.getElementById('room-input').value = '{code}'")
    await b.js("for (const _ of [1, 2]) document.getElementById('join-form').requestSubmit()")
    assert not await b.js("document.getElementById('leave').hidden")
    await b.wait("safety")
    for tab in (a, b):
        assert await tab.js("opened") == 2  # one rendezvous and one relay connection


async def test_a_late_click_cannot_hide_the_refusal(browser: Browser, tmp_path: Path) -> None:
    a, b = await browser.tab(), await browser.tab()
    await b.join(await a.host(make(tmp_path, 10)[0]))
    await b.code()
    await b.js(
        "new MutationObserver(() => document.getElementById('sas-yes').click())"
        ".observe(document.getElementById('failed-title'), {childList: true})"
    )
    await asyncio.sleep(1)  # the buttons are ready
    await a.click("sas-no")
    await until(b, FAILED)
    await asyncio.sleep(0.4)
    assert await b.js(FAILED)


async def test_cancel_after_the_last_piece_tells_the_truth(
    browser: Browser, tmp_path: Path
) -> None:
    a, b = await browser.tab(), await browser.tab()
    await b.join(await a.host(make(tmp_path, 10)[0]))
    code = await b.code()
    # After its approval, this receiver says nothing more.
    await b.js(
        "{const send = WebSocket.prototype.send; let n = 0;"
        "WebSocket.prototype.send = function (d) { if (n++ < 1) send.call(this, d); };"
        "WebSocket.prototype.close = () => {};}"
    )
    await a.type_code(code)
    await b.click("sas-yes")
    await until(a, "document.getElementById('percent').textContent === '100%'")
    await a.click("leave")
    await until(a, FAILED)
    assert await a.text("failed-title") == "Sent, but not confirmed"
    assert "No file was saved" not in await a.text("failed-outcome")


async def test_a_strange_error_code_is_still_an_error(browser: Browser) -> None:
    a = await browser.tab()
    await a.js("""window.WebSocket = class {
        static OPEN = 1; readyState = 1; bufferedAmount = 0;
        constructor() { setTimeout(() => {
            this.onopen();
            this.onmessage({ data: '{"v":1,"type":"error","code":"constructor"}' });
        }); }
        send() {} close() {}
    }""")
    await a.join("123456")
    await until(a, FAILED)
    assert await a.text("failed-title") == "The service refused"


async def test_the_film_tells_a_transfer_in_order(browser: Browser) -> None:
    a = await browser.tab()
    size = {"width": 1280, "height": 800, "deviceScaleFactor": 1, "mobile": False}
    await a.call("Emulation.setDeviceMetricsOverride", **size)
    seen = await a.js("""(async () => {
        const seen = [], track = document.getElementById("track").offsetHeight - innerHeight;
        for (let i = 0; i <= 60; i++) {
            scrollTo(0, track * i / 60);
            await new Promise((r) => setTimeout(r, 120));
            const on = [...document.querySelectorAll(".block")]
                .filter((b) => b.style.visibility === "visible").map((b) => b.id);
            if (on.length > 1) return ["two at once", ...on];
            if (on.length && on[0] !== seen.at(-1)) seen.push(on[0]);
        }
        return seen;
    })()""")
    assert seen == ["hero", "room", "key", "safety", "sealed", "whole"]
    assert not await a.js(DASHBOARD_HIDDEN)
    await a.js("scrollTo(0, 17.4 * .22 * innerHeight)")
    await until(a, "document.getElementById('sealed').style.visibility === 'visible'")
    await a.js("document.querySelector('#sealed [data-open=trust]').click()")
    await a.wait("trust")
    await until(a, SETTLED)
    await asyncio.sleep(2)  # also after the flight, at a height where the browser rounds
    assert await a.js(SETTLED)
