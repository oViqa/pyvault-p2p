"""Peak memory and speed of real service, sender and receiver processes (Linux only).

    uv run python benchmarks/measure_transfer.py --mib 50 --mode relay

It answers the safety code question on both pseudo-terminals after checking that the two codes
are equal, so it measures the normal commands without any bypass.
"""

from __future__ import annotations

import argparse
import hashlib
import os
import pty
import re
import select
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import psutil

LIMIT = 50_000_000
BLOCK = 2**20


class Proc:
    def __init__(self, *args: str) -> None:
        self.fd, child = pty.openpty()
        self.text, self.peak, self.open = "", 0, True
        self.process = subprocess.Popen(
            [sys.executable, "-m", "pyvault", *args], stdin=child, stdout=child, stderr=child
        )
        os.close(child)
        self.ps = psutil.Process(self.process.pid)

    def poll(self) -> None:
        try:
            info = self.ps.memory_info()
            self.peak = max(self.peak, info.rss)
        except psutil.Error:
            pass
        while self.open and select.select([self.fd], [], [], 0)[0]:
            try:
                self.text = (self.text + os.read(self.fd, 65536).decode())[-20_000:]
            except OSError:
                self.open = False


def wait_for(procs: list[Proc], condition, timeout: float) -> None:
    end = time.monotonic() + timeout
    while not condition():
        stopped = any(p.process.poll() not in (None, 0) for p in procs)
        if stopped or time.monotonic() > end:
            raise SystemExit("timeout or early exit:\n" + "\n---\n".join(p.text for p in procs))
        for p in procs:
            p.poll()
        time.sleep(0.01)


def digest(path: Path) -> str:
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--mib", type=int, default=50)
    parser.add_argument("--mode", choices=["direct", "relay"], default="relay")
    args = parser.parse_args()
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = str(s.getsockname()[1])
    procs: list[Proc] = []
    with tempfile.TemporaryDirectory() as tmp:
        fixture, out = Path(tmp) / "fixture.bin", Path(tmp) / "out"
        with fixture.open("wb") as f:
            for _ in range(args.mib):
                f.write(os.urandom(BLOCK))
        try:
            procs.append(Proc("serve", "--port", port))
            wait_for(procs, lambda: _listening(int(port)), 15)
            common = ("--server", f"ws://127.0.0.1:{port}", "--transport", args.mode)
            procs.append(sender := Proc("send", str(fixture), *common))
            wait_for(procs, lambda: re.search(r"Room code: ([\d-]+)", sender.text), 15)
            room = re.search(r"Room code: ([\d-]+)", sender.text)[1]
            procs.append(receiver := Proc("receive", room, "--out", str(out), *common))
            peers = [sender, receiver]
            wait_for(procs, lambda: all("same code?" in p.text for p in peers), 15)
            codes = {re.search(r"Safety code:\s+(\d+ \d+)", p.text)[1] for p in peers}
            if len(codes) != 1:
                raise SystemExit("safety codes differ")
            start = time.perf_counter()
            for p in peers:
                os.write(p.fd, b"y\n")
            wait_for(procs, lambda: all(p.process.poll() is not None for p in peers), 1800)
            elapsed = time.perf_counter() - start
            if any(p.process.returncode for p in peers):
                raise SystemExit("transfer failed:\n" + sender.text + receiver.text)
            if digest(fixture) != digest(out / "fixture.bin"):
                raise SystemExit("digest mismatch")
        finally:
            for p in procs:
                p.process.terminate()
                p.process.wait()
                os.close(p.fd)
    print(f"{args.mib} MiB  {args.mode}  {elapsed:.2f} s  {args.mib / elapsed:.1f} MiB/s")
    for name, p in zip(("service", "sender", "receiver"), procs, strict=True):
        verdict = "" if name == "service" else ("  PASS" if p.peak < LIMIT else "  FAIL")
        print(f"  {name:<9} peak RSS {p.peak} B ({p.peak / 2**20:.1f} MiB){verdict}")


def _listening(port: int) -> bool:
    with socket.socket() as s:
        return s.connect_ex(("127.0.0.1", port)) == 0


if __name__ == "__main__":
    main()
