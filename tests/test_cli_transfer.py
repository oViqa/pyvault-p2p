"""The real commands in separate processes, each on its own pseudo-terminal."""

from __future__ import annotations

import asyncio
import os
import re
import select
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

pty = pytest.importorskip("pty", reason="pseudo-terminals need POSIX")


class Command:
    def __init__(self, *args: str, cwd: Path) -> None:
        self.fd, child = pty.openpty()
        self.text = ""
        self.process = subprocess.Popen(
            [sys.executable, "-m", "pyvault", *args],
            stdin=child,
            stdout=child,
            stderr=child,
            cwd=cwd,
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

    def _run(*args: str) -> Command:
        started.append(Command(*args, cwd=tmp_path))
        return started[-1]

    yield _run
    for command in started:
        command.stop()


@pytest.fixture
async def pair(run, live, tmp_path: Path):
    (tmp_path / "demo.bin").write_bytes(b"secret-content" * 10_000)

    def start(mode: str) -> tuple[Command, Command, str, str]:
        common = ("--server", live.url, "--transport", mode)
        s = run("send", "demo.bin", *common)
        room = s.expect(r"Room code: (\d{3}-\d{3})")
        r = run("receive", room, *common)
        codes = [c.expect(r"Safety code:\s+(\d{3} \d{3})") for c in (s, r)]
        for c in (s, r):
            c.expect(r"same code\?")
        return s, r, *codes  # type: ignore[return-value]

    return start


async def in_thread(fn, *args):
    return await asyncio.to_thread(fn, *args)  # the service runs in this event loop


@pytest.mark.parametrize("mode", ["auto", "relay"])
async def test_send_and_receive(pair, tmp_path: Path, mode: str) -> None:
    s, r, code_s, code_r = await in_thread(pair, mode)
    assert code_s == code_r
    s.answer("y\n")
    r.answer("yes\n")
    assert await in_thread(s.finish) == 0, s.text
    assert await in_thread(r.finish) == 0, r.text
    assert "SENT" in s.text and "RECEIVED" in r.text
    assert "secret-content" not in s.text + r.text
    saved = tmp_path / "received" / "demo.bin"
    assert saved.read_bytes() == (tmp_path / "demo.bin").read_bytes()


async def test_enter_key_declines_and_the_other_side_stops_waiting(pair, tmp_path: Path) -> None:
    s, r, *_ = await in_thread(pair, "auto")
    r.answer("\n")
    assert await in_thread(r.finish) == 3, r.text
    assert await in_thread(s.finish) == 3, s.text  # its prompt was still open
    assert not list((tmp_path / "received").iterdir())


async def test_ctrl_c_at_the_prompt(pair) -> None:
    s, r, *_ = await in_thread(pair, "relay")
    s.process.send_signal(signal.SIGINT)
    assert await in_thread(s.finish) == 130, s.text
    assert await in_thread(r.finish) == 3, r.text


async def test_missing_file_fails_before_pairing(run) -> None:
    s = run("send", "missing.bin")
    assert await in_thread(s.finish) == 7
    assert "Room code" not in s.text
