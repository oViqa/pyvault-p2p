"""Peak memory of sender and receiver on Windows, each in its own process.

    python benchmarks/measure_windows.py 500 relay

measure_transfer.py needs pseudo-terminals, which Windows lacks. This script calls the transfer
engine directly on synthetic data and approves the safety code itself, so it does not include
the prompt or the progress line of the real commands.
"""

from __future__ import annotations

import asyncio
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import psutil

import pyvault.cli  # noqa: F401 - same imports as the real commands
from pyvault.file_manager import SourceFile, prepare_folder
from pyvault.peer_transfer import receive_file, send_file
from pyvault.signaling_server import start_server
from pyvault.transport import host_session, join_session

LIMIT = 50_000_000


async def approve(_: str) -> bool:
    return True


def quiet(_: str) -> None:
    pass


async def peer(kind: str, url: str, mode: str, path: str, room: str = "") -> None:
    if kind == "send":
        source = SourceFile(Path(path))
        transport = await host_session(
            url, mode, "127.0.0.1", None, None, quiet, lambda code: print(code, flush=True)
        )
        result = await send_file(transport, source, approve)
        source.close()
    else:
        transport = await join_session(url, room, mode, ["127.0.0.0/8"], None, quiet)
        result = await receive_file(transport, prepare_folder(Path(path)), approve)
    peak = psutil.Process().memory_info().peak_wset
    verdict = "PASS" if peak < LIMIT else "FAIL"
    print(f"  {kind:<8} {transport.kind} sha256={result.sha256[:16]} peak {peak} B  {verdict}")


async def main(mib: int, mode: str) -> None:
    server, _, _ = await start_server("127.0.0.1", 0)
    url = f"ws://127.0.0.1:{server.sockets[0].getsockname()[1]}"
    me = (sys.executable, __file__)
    with tempfile.TemporaryDirectory() as tmp:
        fixture, out = Path(tmp) / "fixture.bin", Path(tmp) / "out"
        with fixture.open("wb") as f:
            for _ in range(mib):
                f.write(os.urandom(2**20))
        sender = await asyncio.create_subprocess_exec(
            *me, "send", url, mode, str(fixture), stdout=subprocess.PIPE
        )
        room = (await sender.stdout.readline()).decode().strip()
        start = time.perf_counter()
        receiver = await asyncio.create_subprocess_exec(
            *me, "receive", url, mode, str(out), room, stdout=subprocess.PIPE
        )
        texts = await asyncio.gather(sender.communicate(), receiver.communicate())
        print(f"{mib} MiB  {mode}  {time.perf_counter() - start:.2f} s")
        for text, _ in texts:
            print(text.decode().rstrip())
        if sender.returncode or receiver.returncode:
            raise SystemExit("transfer failed")


if __name__ == "__main__":
    if sys.platform != "win32":
        raise SystemExit("Windows only; use measure_transfer.py here")
    if sys.argv[1] in ("send", "receive"):
        asyncio.run(peer(*sys.argv[1:]))
    else:
        asyncio.run(main(int(sys.argv[1]), sys.argv[2]))
