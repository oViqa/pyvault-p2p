"""The real commands in separate processes, each on its own pseudo-terminal."""

from __future__ import annotations

import asyncio
import os
import re
import select
import signal
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

import pytest

pty = pytest.importorskip("pty", reason="pseudo-terminals need POSIX")


class Command:
    def __init__(self, *args: str, cwd: Path, env: dict[str, str] | None = None) -> None:
        self.fd, child = pty.openpty()
        self.text = ""
        self.process = subprocess.Popen(
            [sys.executable, "-m", "pyvault", *args],
            stdin=child,
            stdout=child,
            stderr=child,
            cwd=cwd,
            # The history of the person who runs the tests must stay untouched.
            env={**os.environ, "PYVAULT_DATA_DIR": str(cwd / "data"), **(env or {})},
            start_new_session=True,
        )
        os.close(child)

    def _read(self, wait: float) -> bool:
        if not select.select([self.fd], [], [], wait)[0]:
            return True
        try:
            data = os.read(self.fd, 65536)
        except OSError:  # Linux reports EIO when the other end is closed
            return False
        self.text += data.decode()
        return bool(data)

    def expect(self, pattern: str, timeout: float = 15) -> str:
        end = time.monotonic() + timeout
        while not (found := re.search(pattern, self.text)):
            assert time.monotonic() < end and self._read(0.1), self.text
        return found[1] if found.groups() else found[0]

    def answer(self, text: str) -> None:
        os.write(self.fd, text.encode())

    def finish(self, timeout: float = 15) -> int:
        end = time.monotonic() + timeout
        while self._read(0.1):
            assert time.monotonic() < end, self.text
        return self.process.wait(5)

    def stop(self) -> None:
        if self.process.poll() is None:
            self.process.kill()
            self.process.wait()
        os.close(self.fd)


@pytest.fixture
def run(tmp_path: Path):
    started: list[Command] = []

    def _run(*args: str, env: dict[str, str] | None = None) -> Command:
        started.append(Command(*args, cwd=tmp_path, env=env))
        return started[-1]

    yield _run
    for command in started:
        command.stop()


def safety_code(s: Command, r: Command) -> str:
    """Wait for both questions. Only the receiver sees the code."""
    code = r.expect(r"Safety code:\s+(\d{3} \d{3})")
    r.expect(r"it matches\?")
    s.expect(r"six digits")
    assert code not in s.text
    return code


def approve(s: Command, r: Command) -> None:
    s.answer(safety_code(s, r) + "\n")
    r.answer("y\n")


@pytest.fixture
async def pair(run, live, tmp_path: Path):
    (tmp_path / "demo.bin").write_bytes(b"secret-content" * 10_000)

    def start(mode: str, *extra: str) -> tuple[Command, Command, str]:
        common = ("--server", live.url, "--transport", mode, *extra)
        s = run("send", "demo.bin", *common)
        room = s.expect(r"Room code: (\d{3}-\d{3})")
        r = run("receive", room, *common)
        return s, r, safety_code(s, r)

    return start


async def in_thread(fn, *args):
    return await asyncio.to_thread(fn, *args)  # the service runs in this event loop


@pytest.mark.parametrize("mode", ["auto", "relay"])
async def test_send_and_receive(pair, tmp_path: Path, mode: str) -> None:
    s, r, code = await in_thread(pair, mode)
    s.answer(code + "\n")
    r.answer("yes\n")
    assert await in_thread(s.finish) == 0, s.text
    assert await in_thread(r.finish) == 0, r.text
    assert "SENT" in s.text and "RECEIVED" in r.text
    assert "secret-content" not in s.text + r.text
    saved = tmp_path / "received" / "demo.bin"
    assert saved.read_bytes() == (tmp_path / "demo.bin").read_bytes()
    assert not (tmp_path / "data").exists()  # the history is off by default


async def test_enter_key_declines_and_the_other_side_stops_waiting(pair, tmp_path: Path) -> None:
    s, r, *_ = await in_thread(pair, "auto")
    r.answer("\n")
    assert await in_thread(r.finish) == 3, r.text
    assert await in_thread(s.finish) == 3, s.text  # its prompt was still open
    assert not list((tmp_path / "received").iterdir())


@pytest.mark.parametrize("typed", ["y", "wrong"])
async def test_the_sender_cannot_approve_without_the_code(pair, tmp_path: Path, typed: str) -> None:
    s, r, code = await in_thread(pair, "relay")
    r.answer("y\n")  # as an attacker in the middle would answer
    if typed == "wrong":
        typed = f"{(int(code.replace(' ', '')) + 1) % 10**6:06d}"
    for tries in range(1, 4):
        s.answer(typed + "\n")
        await in_thread(s.expect, r"(?s)" + r"not the code.*" * tries)
    assert await in_thread(s.finish) == 3, s.text
    assert await in_thread(r.finish) == 3, r.text
    assert not list((tmp_path / "received").iterdir())


async def test_ctrl_c_at_the_prompt(pair) -> None:
    s, r, *_ = await in_thread(pair, "relay")
    s.process.send_signal(signal.SIGINT)
    assert await in_thread(s.finish) == 130, s.text
    assert await in_thread(r.finish) == 3, r.text


def recorded(tmp_path: Path) -> set[tuple[str, str, int | None, str, bool]]:
    with sqlite3.connect(tmp_path / "data" / "history.db") as db:
        rows = db.execute("SELECT direction, result, size, path, duration_ms FROM transfers")
        return {(*row[:4], row[4] is not None) for row in rows}


@pytest.mark.parametrize(("mode", "path"), [("auto", "direct"), ("relay", "relay")])
async def test_history_holds_nothing_private(
    pair, run, live, tmp_path: Path, mode: str, path: str
) -> None:
    s, r, sas = await in_thread(pair, mode, "--history")
    s.answer(sas + "\n")
    r.answer("y\n")
    assert await in_thread(s.finish) == 0, s.text
    assert await in_thread(r.finish) == 0, r.text
    size = (tmp_path / "demo.bin").stat().st_size
    assert recorded(tmp_path) == {("sent", "ok", size, path, True)} | {
        ("received", "ok", size, path, True)
    }

    room = s.expect(r"Room code: (\d{3}-\d{3})")
    digest = s.expect(r"sha256=([0-9a-f]{64})")
    port = live.url.rsplit(":", 1)[1]
    private = [str(tmp_path), "demo", "received/", "127.0.0.1", live.url, f":{port}", digest]
    for code in (sas, room):
        digits = re.sub(r"\D", "", code)
        private += [code, digits, f"{digits[:3]} {digits[3:]}", f"{digits[:3]}-{digits[3:]}"]
    files = list((tmp_path / "data").iterdir())
    raw = b"".join(f.read_bytes() for f in files).lower()
    assert [f.name for f in files] == ["history.db"]
    assert b"relay" in raw or b"direct" in raw  # the search does look at the stored rows
    assert [p for p in private if p.lower().encode() in raw] == []
    assert bytes.fromhex(digest) not in raw

    listing = run("history", "list")
    assert await in_thread(listing.finish) == 0
    assert listing.text.count(f" {size} ") == 2, listing.text


async def test_history_of_a_declined_transfer(pair, tmp_path: Path) -> None:
    s, r, *_ = await in_thread(pair, "auto", "--history")
    r.answer("n\n")
    assert (await in_thread(r.finish), await in_thread(s.finish)) == (3, 3)
    size = (tmp_path / "demo.bin").stat().st_size
    assert recorded(tmp_path) == {
        ("sent", "declined", size, "direct", False),
        ("received", "declined", None, "direct", False),
    }


async def test_history_after_ctrl_c(pair, tmp_path: Path) -> None:
    s, r, *_ = await in_thread(pair, "relay", "--history")
    s.process.send_signal(signal.SIGINT)
    assert (await in_thread(s.finish), await in_thread(r.finish)) == (130, 3)
    assert {row[:2] for row in recorded(tmp_path)} == {
        ("sent", "cancelled"),
        ("received", "declined"),
    }


async def test_broken_history_does_not_change_the_result(pair, tmp_path: Path) -> None:
    (tmp_path / "data").mkdir(mode=0o700)
    broken = tmp_path / "data" / "history.db"
    broken.write_bytes(b"not a database" * 100)
    broken.chmod(0o600)
    s, r, code = await in_thread(pair, "auto", "--history")
    s.answer(code + "\n")
    r.answer("y\n")
    for c in (s, r):
        assert await in_thread(c.finish) == 0, c.text
        assert "warning: this transfer is not in the history" in c.text
        assert "Traceback" not in c.text
    assert "SENT" in s.text and "RECEIVED" in r.text
    assert broken.read_bytes() == b"not a database" * 100


@pytest.mark.parametrize("name", ["SIGTERM", "SIGHUP"])
async def test_stop_signals_clean_up_like_ctrl_c(run, live, tmp_path: Path, name: str) -> None:
    """Closing the terminal window or a system shutdown must not leave a partial file."""
    with (tmp_path / "big.bin").open("wb") as f:
        f.truncate(4 * 2**30)  # sparse, and too long to finish first
    common = ("--server", live.url, "--transport", "relay")

    def transfer() -> tuple[int, int]:
        s = run("send", "big.bin", *common)
        r = run("receive", s.expect(r"Room code: (\d{3}-\d{3})"), *common)
        approve(s, r)
        r.expect(r"[1-9]\d*\.\d / 4096\.0 MiB")
        assert os.listdir(tmp_path / "received")
        r.process.send_signal(getattr(signal, name))
        return r.finish(), s.finish()

    assert await in_thread(transfer) == (130, 5)
    assert os.listdir(tmp_path / "received") == []


async def test_name_that_the_output_encoding_lacks(run, live, tmp_path: Path) -> None:
    """Redirected output on Windows often uses cp1252, which has no Arabic letters."""
    (tmp_path / "\u062a\u0642\u0631\u064a\u0631.pdf").write_bytes(b"x")
    common = ("--server", live.url, "--transport", "relay")

    def transfer() -> tuple[int, int]:
        cp1252 = {"PYTHONIOENCODING": "cp1252"}
        s = run("send", "\u062a\u0642\u0631\u064a\u0631.pdf", *common, env=cp1252)
        r = run("receive", s.expect(r"Room code: (\d{3}-\d{3})"), *common, env=cp1252)
        approve(s, r)
        return s.finish(), r.finish()

    assert await in_thread(transfer) == (0, 0)
    assert len(os.listdir(tmp_path / "received")) == 1


async def test_missing_file_fails_before_pairing(run) -> None:
    s = run("send", "missing.bin")
    assert await in_thread(s.finish) == 7
    assert "Room code" not in s.text
