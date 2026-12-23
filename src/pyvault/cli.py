"""Command-line interface. Thin layer: all logic lives in the engine modules."""

from __future__ import annotations

import asyncio
import contextlib
import getpass
import ipaddress
import logging
import os
import sys
import threading
import time
from collections.abc import Coroutine
from pathlib import Path
from typing import Annotated, Any, cast

import typer

from . import __version__
from .config import DEMO_SECRET_ENV, PUBLIC_DEMO_RELAY_BYTE_CAP, ServerLimits, resolve_server
from .exceptions import ExitCode, PyVaultError
from .signaling_server import format_room_code, normalize_room_code
from .transport import Mode

# show_locals stays off: a crash traceback must never print the demo secret or, later, keys.
app = typer.Typer(
    add_completion=False,
    no_args_is_help=True,
    pretty_exceptions_show_locals=False,
    help="PyVaultP2P (academic prototype)",
)
probe_app = typer.Typer(
    no_args_is_help=True,
    help="Connectivity probe with synthetic, unencrypted filler data. Not a file transfer.",
)
app.add_typer(probe_app, name="probe")

MIN_SECRET_LEN = 20


def _version(value: bool) -> None:
    if value:
        typer.echo(f"pyvault {__version__}")
        raise typer.Exit()


@app.callback()
def _root(
    version: Annotated[
        bool, typer.Option("--version", callback=_version, is_eager=True, help="Show version.")
    ] = False,
) -> None:
    pass


def _run(coro: Coroutine[Any, Any, None]) -> None:
    try:
        asyncio.run(coro)
    except PyVaultError as exc:
        typer.secho(f"error: {exc}", fg="red", err=True)
        raise typer.Exit(int(exc.exit_code)) from None
    except KeyboardInterrupt:
        typer.secho("cancelled", fg="yellow", err=True)
        raise typer.Exit(130) from None


def _access_secret(prompt: bool) -> str | None:
    """Demo secret from a hidden prompt or the environment; never from argv or URLs."""
    if prompt:
        return getpass.getpass("Demo access secret (hidden): ")
    value = os.environ.get(DEMO_SECRET_ENV)
    return value or None


ServerOpt = Annotated[
    str | None, typer.Option("--server", help="Base URL, e.g. wss://host. Else $PYVAULT_SERVER.")
]
TransportOpt = Annotated[str, typer.Option("--transport", help="auto | direct | relay")]
AccessOpt = Annotated[
    bool,
    typer.Option("--access-prompt", help=f"Ask for the demo secret (else ${DEMO_SECRET_ENV})."),
]


def _is_loopback(host: str) -> bool:
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:  # a name such as "localhost" could resolve to anything
        return False


def _mode(value: str) -> Mode:
    if value in ("auto", "direct", "relay"):
        return cast(Mode, value)
    raise typer.BadParameter("--transport must be auto, direct or relay")


@app.command()
def serve(
    host: Annotated[str, typer.Option(help="Interface to bind.")] = "127.0.0.1",
    port: Annotated[int, typer.Option(help="TCP port.")] = 8765,
    public_demo: Annotated[
        bool,
        typer.Option(
            "--public-demo",
            help="Require a demo access secret and apply lower caps (for a temporary tunnel).",
        ),
    ] = False,
) -> None:
    """Run the rendezvous (/signal) and relay (/relay) in the foreground. Ctrl+C stops it."""
    from .signaling_server import run_forever

    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")
    limits = ServerLimits()
    secret: str | None = None
    if public_demo:
        if not _is_loopback(host):
            raise typer.BadParameter("--public-demo keeps the origin on loopback; use 127.0.0.1")
        secret = os.environ.get(DEMO_SECRET_ENV) or getpass.getpass(
            "Set the demo access secret (hidden): "
        )
        if len(secret) < MIN_SECRET_LEN:
            typer.secho(f"error: secret must be at least {MIN_SECRET_LEN} characters", err=True)
            raise typer.Exit(int(ExitCode.USAGE))
        limits = ServerLimits(relay_byte_cap=PUBLIC_DEMO_RELAY_BYTE_CAP, max_relay_sessions=2)
    typer.echo(f"pyvault service on ws://{host}:{port}  (paths /signal, /relay, /healthz)")
    if public_demo:
        typer.echo("public-demo mode: access secret required, relay cap 64 MiB per session")
    typer.echo("Press Ctrl+C to stop. Nothing is stored on disk.")
    _run(run_forever(host, port, limits, secret))


@probe_app.command("host")
def probe_host_cmd(
    server: ServerOpt = None,
    transport: TransportOpt = "auto",
    frames: Annotated[int, typer.Option(min=1, max=256)] = 16,
    size: Annotated[int, typer.Option(min=1, max=65536)] = 65536,
    bind: Annotated[str, typer.Option(help="Direct listener interface.")] = "127.0.0.1",
    advertise: Annotated[str | None, typer.Option(help="Address to advertise for direct.")] = None,
    access_prompt: AccessOpt = False,
) -> None:
    """Create a room and echo-test synthetic frames with the peer that joins it."""
    from .diagnostics import probe_host

    url = resolve_server(server)
    mode = _mode(transport)
    access = _access_secret(access_prompt)

    def on_room(code: str) -> None:
        typer.secho(f"Room code: {format_room_code(code)}", bold=True)
        typer.echo("On the other device run:  pyvault probe join <room code> (same --server)")

    async def go() -> None:
        r = await probe_host(
            url,
            mode,
            frames,
            size,
            bind,
            advertise,
            access,
            typer.echo,
            on_room,
        )
        typer.secho(
            f"PROBE OK  path={r.path}  frames={r.frames}  bytes_each_way={r.bytes_each_way}  "
            f"first_rtt_ms={r.rtt_first_ms:.1f}  elapsed_s={r.elapsed_s:.2f}  "
            f"sha256={r.digest[:16]}...",
            fg="green",
        )

    _run(go())


@probe_app.command("join")
def probe_join_cmd(
    room: Annotated[str, typer.Argument(help="Six-digit room code, e.g. 739-412")],
    server: ServerOpt = None,
    transport: TransportOpt = "auto",
    frames: Annotated[int, typer.Option(min=1, max=256)] = 16,
    allow_direct_net: Annotated[
        list[str] | None,
        typer.Option(help="Network the receiver may connect to directly (repeatable)."),
    ] = None,
    access_prompt: AccessOpt = False,
) -> None:
    """Join a probe room and echo the synthetic frames back."""
    from .diagnostics import probe_join
    from .transport import DEFAULT_DIRECT_NETS

    url = resolve_server(server)
    mode = _mode(transport)
    try:
        code = normalize_room_code(room)
    except ValueError as exc:
        raise typer.BadParameter(str(exc)) from None
    nets = list(allow_direct_net or DEFAULT_DIRECT_NETS)
    access = _access_secret(access_prompt)

    async def go() -> None:
        r = await probe_join(url, code, mode, frames, nets, access, typer.echo)
        typer.secho(
            f"PROBE OK  path={r.path}  frames={r.frames}  bytes_each_way={r.bytes_each_way}  "
            f"elapsed_s={r.elapsed_s:.2f}  sha256={r.digest[:16]}...",
            fg="green",
        )

    _run(go())


# ---------------------------------------------------------------- file transfer


def _require_terminal() -> None:
    """The safety code needs a person: a piped "y" would silently skip the verification."""
    if not sys.stdin.isatty():
        typer.secho("error: run this in an interactive terminal (safety code check)", err=True)
        raise typer.Exit(int(ExitCode.USAGE))


def _discard_typed_input() -> None:
    """Forget keys pressed before the safety code was visible: they cannot be an answer to it."""
    if sys.platform == "win32":
        import msvcrt

        while msvcrt.kbhit():
            msvcrt.getwch()
    else:
        import termios

        with contextlib.suppress(termios.error):
            termios.tcflush(sys.stdin.fileno(), termios.TCIFLUSH)


async def _ask_safety_code(sas: str) -> bool:
    """Show the code and wait for the answer without blocking the event loop."""
    loop = asyncio.get_running_loop()
    answer: asyncio.Future[bytes] = loop.create_future()

    def deliver(data: bytes) -> None:
        if not answer.done():
            answer.set_result(data)

    def read() -> None:
        try:
            data = os.read(sys.stdin.fileno(), 1024)
        except OSError:
            data = b""
        with contextlib.suppress(RuntimeError):  # the program is already ending
            loop.call_soon_threadsafe(deliver, data)

    _discard_typed_input()
    typer.secho(f"\nSafety code:  {sas}", bold=True)
    typer.echo("Compare it with the other person, in person or by phone, not in a chat.")
    typer.echo("Do both screens show the same code? [y/N] ", nl=False)
    # A daemon thread, not input(): if the other side refuses, this side must not stay blocked.
    threading.Thread(target=read, daemon=True).start()
    try:
        data = await answer
    except asyncio.CancelledError:
        typer.echo()
        raise
    if not data:
        raise EOFError
    return data.strip().lower() in (b"y", b"yes")


class _ProgressLine:
    """One line, refreshed at most five times per second, and only on a terminal."""

    def __init__(self) -> None:
        self._start = self._last = time.perf_counter()
        self._enabled = sys.stderr.isatty()
        self._open = False

    def __call__(self, done: int, total: int) -> None:
        now = time.perf_counter()
        if done == 0:
            self._start = now
        if not self._enabled or (done < total and now - self._last < 0.2):
            return
        self._last = now
        percent = 100 * done // total if total else 100
        speed = done / 2**20 / max(now - self._start, 1e-6)
        line = f"{percent:3d}%  {done / 2**20:.1f} / {total / 2**20:.1f} MiB  {speed:.1f} MiB/s"
        typer.echo(f"\r{line:<60}", nl=False, err=True)
        self._open = True

    def finish(self) -> None:
        if self._open:
            typer.echo(err=True)
            self._open = False


@app.command()
def send(
    file: Annotated[Path, typer.Argument(help="The file to send.")],
    server: ServerOpt = None,
    transport: TransportOpt = "auto",
    bind: Annotated[str, typer.Option(help="Direct listener interface.")] = "127.0.0.1",
    advertise: Annotated[str | None, typer.Option(help="Address to advertise for direct.")] = None,
    access_prompt: AccessOpt = False,
) -> None:
    """Send one file, end-to-end encrypted, to the person who enters the room code."""
    from .file_manager import SourceFile
    from .peer_transfer import send_file
    from .transport import host_session

    url = resolve_server(server)
    mode = _mode(transport)
    _require_terminal()

    def on_room(code: str) -> None:
        typer.secho(f"Room code: {format_room_code(code)}", bold=True)
        typer.echo("On the other device run:  pyvault receive <room code> (same --server)")

    async def go() -> None:
        source = SourceFile(file)
        line = _ProgressLine()
        try:
            access = _access_secret(access_prompt)
            path = await host_session(url, mode, bind, advertise, access, typer.echo, on_room)
            result = await send_file(path, source, _ask_safety_code, line)
        finally:
            line.finish()
            source.close()
        typer.secho(
            f"SENT  {source.name}  {result.size} bytes  path={path.kind}  "
            f"sha256={result.sha256}\nThe receiver verified and saved the file.",
            fg="green",
        )

    _run(go())


@app.command()
def receive(
    room: Annotated[str, typer.Argument(help="Six-digit room code, e.g. 739-412")],
    out: Annotated[Path, typer.Option("--out", help="Folder for the file.")] = Path("received"),
    server: ServerOpt = None,
    transport: TransportOpt = "auto",
    allow_direct_net: Annotated[
        list[str] | None,
        typer.Option(help="Network the receiver may connect to directly (repeatable)."),
    ] = None,
    access_prompt: AccessOpt = False,
) -> None:
    """Receive one file. It is saved only after the safety code and SHA-256 checks."""
    from .file_manager import prepare_folder
    from .peer_transfer import Metadata, receive_file
    from .transport import DEFAULT_DIRECT_NETS, join_session

    url = resolve_server(server)
    mode = _mode(transport)
    try:
        code = normalize_room_code(room)
    except ValueError as exc:
        raise typer.BadParameter(str(exc)) from None
    nets = list(allow_direct_net or DEFAULT_DIRECT_NETS)
    _require_terminal()

    def on_metadata(meta: Metadata) -> None:
        typer.echo(f"Receiving {meta.filename} ({meta.size} bytes)")

    async def go() -> None:
        folder = prepare_folder(out)
        access = _access_secret(access_prompt)
        path = await join_session(url, code, mode, nets, access, typer.echo)
        line = _ProgressLine()
        try:
            result = await receive_file(path, folder, _ask_safety_code, line, on_metadata)
        finally:
            line.finish()
        typer.secho(
            f"RECEIVED  {result.path}  {result.size} bytes  path={path.kind}  "
            f"sha256={result.sha256}",
            fg="green",
        )
        if not result.acknowledged:
            typer.secho("warning: the sender could not be told that it worked", fg="yellow")

    _run(go())


def main() -> None:
    app()
