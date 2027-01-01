"""Command-line interface. Thin layer: all logic lives in the engine modules."""

from __future__ import annotations

import asyncio
import contextlib
import getpass
import io
import ipaddress
import logging
import os
import signal
import sys
import threading
import time
from collections.abc import Coroutine, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Annotated, Any, cast

import typer

from . import __version__
from . import history as store
from .config import (
    CLOUDFLARE_IP_HEADER,
    DEMO_SECRET_ENV,
    MIN_SECRET_LEN,
    MONGO_URI_ENV,
    PUBLIC_DEMO_LIMITS,
    SAFETY_CODE_TRIES,
    ServerLimits,
    resolve_server,
)
from .exceptions import ExitCode, PyVaultError, UsageError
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
history_app = typer.Typer(no_args_is_help=True, help="Transfers recorded with --history.")
app.add_typer(history_app, name="history")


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


def _printable(text: str) -> str:
    """Replace characters that could control the terminal or reorder the text."""
    return "".join(c if c.isprintable() else "?" for c in text)


async def _stoppable(coro: Coroutine[Any, Any, None]) -> None:
    """Closing the terminal or a shutdown must clean up like Ctrl+C, which asyncio handles.

    Windows has no such signals: a closed window there can leave a ``.part`` file.
    """
    task = asyncio.current_task()
    if sys.platform != "win32" and task is not None:
        for number in (signal.SIGTERM, signal.SIGHUP):
            if signal.getsignal(number) is not signal.SIG_IGN:  # respect nohup
                asyncio.get_running_loop().add_signal_handler(number, task.cancel)
    await coro


def _run(coro: Coroutine[Any, Any, None]) -> None:
    try:
        asyncio.run(_stoppable(coro))
    except PyVaultError as exc:
        typer.secho(f"error: {_printable(str(exc))}", fg="red", err=True)
        raise typer.Exit(int(exc.exit_code)) from None
    except (KeyboardInterrupt, asyncio.CancelledError):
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
HistoryOpt = Annotated[
    bool,
    typer.Option(
        "--history",
        help="Record time, result, size, path type and duration on this computer. "
        "Never the file name, codes or addresses.",
    ),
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
    web: Annotated[
        bool, typer.Option("--web", help="Also serve the web client, for browsers.")
    ] = False,
    web_origin: Annotated[
        list[str] | None,
        typer.Option(
            "--web-origin",
            help="Public address of the web client, e.g. https://name.example (repeatable). "
            "This computer is always allowed with --web.",
        ),
    ] = None,
    behind_cloudflare: Annotated[
        bool,
        typer.Option(
            "--behind-cloudflare",
            help="Count visitors by the address that a Cloudflare tunnel on this computer reports.",
        ),
    ] = False,
    stats: Annotated[
        bool,
        typer.Option(
            "--stats",
            help="Keep anonymous session statistics in MongoDB: day, outcome, size range and "
            f"duration. Needs ${MONGO_URI_ENV}.",
        ),
    ] = False,
) -> None:
    """Run the rendezvous (/signal) and relay (/relay) in the foreground. Ctrl+C stops it."""
    from .web_files import check_origin

    if (web_origin or stats) and not web:
        raise typer.BadParameter("--web-origin and --stats only make sense with --web")
    try:
        origins = [check_origin(o) for o in web_origin or []]
    except PyVaultError as exc:
        raise typer.BadParameter(str(exc)) from None
    if behind_cloudflare and not _is_loopback(host):
        raise typer.BadParameter("--behind-cloudflare needs the tunnel here; use --host 127.0.0.1")
    mongo_uri = os.environ.get(MONGO_URI_ENV) if stats else None
    if stats and not mongo_uri:
        raise typer.BadParameter(f"--stats needs the MongoDB address in ${MONGO_URI_ENV}")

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
        limits = PUBLIC_DEMO_LIMITS
    typer.echo(f"pyvault service on ws://{host}:{port}  (paths /signal, /relay, /healthz)")
    if public_demo:
        typer.echo("public-demo mode: secret required, relay cap 64 MiB and 30 min per session")
    if web:
        origins += [f"http://127.0.0.1:{port}", f"http://localhost:{port}"]
        typer.echo(f"web client on http://localhost:{port}/")
        for origin in origins[:-2]:
            typer.echo(f"web client allowed from {origin}")
    if stats:
        typer.echo("statistics on: day, outcome, size range and duration go to MongoDB")
        typer.echo("Press Ctrl+C to stop. No file, name, address or code is stored.")
    else:
        typer.echo("Press Ctrl+C to stop. Nothing is stored on disk.")
    header = CLOUDFLARE_IP_HEADER if behind_cloudflare else None
    _run(_serve(host, port, limits, secret, origins, web, mongo_uri, header))


async def _serve(
    host: str,
    port: int,
    limits: ServerLimits,
    secret: str | None,
    origins: list[str],
    web: bool,
    mongo_uri: str | None,
    header: str | None,
) -> None:
    from .signaling_server import run_forever
    from .web_files import Page, service_pages

    if not web:
        await run_forever(host, port, limits, secret, client_ip_header=header)
        return

    pages = service_pages(secret is not None)
    if mongo_uri is None:
        await run_forever(
            host, port, limits, secret, web_origins=origins, pages=pages, client_ip_header=header
        )
        return

    try:
        from .stats import StatsStore
    except ImportError:
        raise UsageError('statistics need PyMongo: install "pyvault-p2p[web]"') from None
    async with StatsStore(mongo_uri) as store:
        pages["/api/stats"] = lambda: Page("application/json", store.snapshot())
        await run_forever(
            host,
            port,
            limits,
            secret,
            web_origins=origins,
            pages=pages,
            on_session_end=store.record,
            client_ip_header=header,
        )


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


async def _read_line(prompt: str) -> str:
    """Ask one question without blocking the event loop."""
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

    typer.echo(prompt, nl=False)
    # A daemon thread, not input(): if the other side refuses, this side must not stay blocked.
    threading.Thread(target=read, daemon=True).start()
    try:
        data = await answer
    except asyncio.CancelledError:
        typer.echo()
        raise
    if not data:
        raise EOFError
    return data.decode("utf-8", "replace").strip()


async def _read_safety_code_aloud(sas: str) -> bool:
    """Receiver: show the code. The sender types it, so here a person only reports the result."""
    _discard_typed_input()
    typer.secho(f"\nSafety code:  {sas}", bold=True)
    typer.echo("Read it to the other person, in person or by phone, not in a chat.")
    answer = await _read_line("Did they say that it matches? [y/N] ")
    return answer.lower() in ("y", "yes")


async def _type_their_safety_code(sas: str) -> bool:
    """Sender: type what the other person reads aloud. The file depends on this check, so the code
    is never shown here: nobody can approve without having heard the other side."""
    _discard_typed_input()
    typer.echo("\nAsk the other person to read their safety code, in person or by phone.")
    for left in range(SAFETY_CODE_TRIES - 1, -1, -1):
        typed = await _read_line("Type their six digits (Enter alone stops): ")
        if not typed:
            return False
        if typed.replace(" ", "").replace("-", "") == sas.replace(" ", ""):
            return True
        typer.secho("This is not the code of this connection.", fg="red")
        if left:
            typer.echo("Ask them to read it again. If it still differs, stop.")
    return False


class _ProgressLine:
    """One line, refreshed at most five times per second, and only on a terminal."""

    def __init__(self) -> None:
        self._start = self._last = time.perf_counter()
        self._enabled = sys.stderr.isatty()
        self._open = False
        self._streaming = False
        self.seconds: float | None = None  # from the first progress call to finish()

    def __call__(self, done: int, total: int) -> None:
        now = time.perf_counter()
        if done == 0:
            self._start = now
            self._streaming = True
        if not self._enabled or (done < total and now - self._last < 0.2):
            return
        self._last = now
        percent = 100 * done // total if total else 100
        speed = done / 2**20 / max(now - self._start, 1e-6)
        line = f"{percent:3d}%  {done / 2**20:.1f} / {total / 2**20:.1f} MiB  {speed:.1f} MiB/s"
        typer.echo(f"\r{line:<60}", nl=False, err=True)
        self._open = True

    def finish(self) -> None:
        if self._streaming:
            self.seconds = time.perf_counter() - self._start
        if self._open:
            typer.echo(err=True)
            self._open = False


@dataclass
class _Attempt:
    """What a transfer reports about itself while it runs."""

    line: _ProgressLine = field(default_factory=_ProgressLine)
    path: str | None = None
    size: int | None = None
    saved: Path | None = None
    done: bool = False


_RESULTS = {
    int(ExitCode.DECLINED): "declined",
    int(ExitCode.UNCONFIRMED): "unconfirmed",
    130: "cancelled",
}


def _run_transfer(
    coro: Coroutine[Any, Any, None], attempt: _Attempt, direction: str, keep: bool
) -> None:
    """Run the transfer and, if the user asked for it, record how it ended.

    The record is written after the event loop has stopped, whatever the outcome.
    """
    result = "failed"
    try:
        _run(coro)
    except typer.Exit as exc:
        result = _RESULTS.get(exc.exit_code, "failed")
        raise
    finally:
        if keep and attempt.path:  # without a path, no peer was ever connected
            _record(attempt, direction, "ok" if attempt.done else result)


def _record(attempt: _Attempt, direction: str, result: str) -> None:
    """Never raises: the history must not change the exit code of a transfer."""
    try:
        seconds = attempt.line.seconds
        store.add(
            store.Record(
                finished_at=int(time.time()),
                direction=direction,
                result=result,
                size=attempt.size,
                path=attempt.path or "",
                duration_ms=None if seconds is None else round(seconds * 1000),
            )
        )
    except (Exception, KeyboardInterrupt) as exc:
        reason = str(exc) if isinstance(exc, PyVaultError) else type(exc).__name__
        with contextlib.suppress(OSError):
            typer.secho(
                f"warning: this transfer is not in the history: {reason}", fg="yellow", err=True
            )


@app.command()
def send(
    file: Annotated[Path, typer.Argument(help="The file to send.")],
    server: ServerOpt = None,
    transport: TransportOpt = "auto",
    bind: Annotated[str, typer.Option(help="Direct listener interface.")] = "127.0.0.1",
    advertise: Annotated[str | None, typer.Option(help="Address to advertise for direct.")] = None,
    access_prompt: AccessOpt = False,
    history: HistoryOpt = False,
) -> None:
    """Send one file, end-to-end encrypted, to the person who enters the room code."""
    from .file_manager import SourceFile
    from .peer_transfer import send_file
    from .transport import host_session

    url = resolve_server(server)
    mode = _mode(transport)
    _require_terminal()
    access = _access_secret(access_prompt)
    attempt = _Attempt()

    def on_room(code: str) -> None:
        typer.secho(f"Room code: {format_room_code(code)}", bold=True)
        typer.echo("On the other device run:  pyvault receive <room code> (same --server)")

    async def go() -> None:
        source = SourceFile(file)
        attempt.size = source.size
        try:
            path = await host_session(url, mode, bind, advertise, access, typer.echo, on_room)
            attempt.path = path.kind
            result = await send_file(path, source, _type_their_safety_code, attempt.line)
            attempt.done = True
        finally:
            attempt.line.finish()
            source.close()
        typer.secho(
            f"SENT  {source.name}  {result.size} bytes  path={path.kind}  "
            f"sha256={result.sha256}\nThe receiver verified and saved the file.",
            fg="green",
        )

    _run_transfer(go(), attempt, "sent", history)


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
    history: HistoryOpt = False,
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
    access = _access_secret(access_prompt)
    attempt = _Attempt()

    def on_saved(file: Path) -> None:
        attempt.saved = file

    def on_metadata(meta: Metadata) -> None:
        attempt.size = meta.size
        typer.echo(f"Receiving {meta.filename} ({meta.size} bytes)")

    async def go() -> None:
        folder = prepare_folder(out)
        path = await join_session(url, code, mode, nets, access, typer.echo)
        attempt.path = path.kind
        try:
            result = await receive_file(
                path, folder, _read_safety_code_aloud, attempt.line, on_metadata, on_saved=on_saved
            )
            attempt.done = True
        finally:
            attempt.line.finish()
            if attempt.saved and not attempt.done:  # stopped too late: say so
                attempt.done = True
                typer.echo(f"The file was already complete and saved: {attempt.saved}")
        typer.secho(
            f"RECEIVED  {result.path}  {result.size} bytes  path={path.kind}  "
            f"sha256={result.sha256}",
            fg="green",
        )
        if not result.acknowledged:
            typer.secho("warning: the sender could not be told that it worked", fg="yellow")

    _run_transfer(go(), attempt, "received", history)


# ---------------------------------------------------------------- history


@contextlib.contextmanager
def _history_errors() -> Iterator[None]:
    try:
        yield
    except PyVaultError as exc:
        typer.secho(f"error: {exc}", fg="red", err=True)
        raise typer.Exit(int(exc.exit_code)) from None


@history_app.command("list")
def history_list(
    limit: Annotated[
        int, typer.Option(min=1, max=store.MAX_LIST, help="How many, newest first.")
    ] = 20,
) -> None:
    """Show the most recent recorded transfers."""
    with _history_errors():
        records = store.latest(limit)
    if not records:
        typer.echo("The history is empty. Use --history with send or receive to record a transfer.")
        return
    typer.echo(
        f"{'TIME (UTC)':<19}  {'DIRECTION':<9}  {'RESULT':<11}  {'PATH':<6}  {'BYTES':>12}  SECONDS"
    )
    for r in records:
        size = "-" if r.size is None else str(r.size)
        seconds = "-" if r.duration_ms is None else f"{r.duration_ms / 1000:.1f}"
        typer.echo(
            f"{r.time:<19}  {r.direction:<9}  {r.result:<11}  {r.path:<6}  {size:>12}  {seconds:>7}"
        )


@history_app.command("clear")
def history_clear() -> None:
    """Delete all recorded transfers, after a confirmation. Files are not touched."""
    with _history_errors():
        total = store.count()
        if not total:
            typer.echo("The history is empty.")
            return
        typer.echo(f"Delete all records ({total})? This cannot be undone. [y/N] ", nl=False)
        try:
            answer = input().strip().lower()
        except EOFError:
            answer = ""
        except KeyboardInterrupt:
            typer.secho("\ncancelled", fg="yellow", err=True)
            raise typer.Exit(130) from None
        if answer not in ("y", "yes"):
            typer.echo("Nothing was deleted.")
            raise typer.Exit(int(ExitCode.DECLINED))
        typer.echo(f"Deleted records: {store.clear()}")


def main() -> None:
    # Redirected output may use an encoding that lacks a letter of the peer's file name. Print
    # an escape instead of crashing.
    for stream in (sys.stdout, sys.stderr):
        if isinstance(stream, io.TextIOWrapper):
            stream.reconfigure(errors="backslashreplace")
    app()
