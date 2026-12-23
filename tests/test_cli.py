"""CLI: usage errors exit 2 with a short message, and output never contains the demo secret."""

from __future__ import annotations

import socket
from pathlib import Path
from types import SimpleNamespace

import pytest
import typer
from typer.testing import CliRunner

from pyvault import __version__, cli
from pyvault.cli import app
from pyvault.config import DEMO_SECRET_ENV
from pyvault.exceptions import ProtocolError

SECRET = "CANARY-" * 4
runner = CliRunner()


def test_version() -> None:
    result = runner.invoke(app, ["--version"])
    assert result.exit_code == 0
    assert __version__ in result.output


@pytest.mark.parametrize(
    "args",
    [
        ["probe", "host", "--transport", "teleport"],
        ["probe", "join", "123456", "--transport", "teleport"],
        ["probe", "join", "12345"],
    ],
)
def test_bad_arguments_are_usage_errors(args: list[str]) -> None:
    assert runner.invoke(app, args).exit_code == 2


@pytest.mark.parametrize("host", ["localhost", "0.0.0.0", "192.168.1.20"])
def test_public_demo_requires_loopback_literal(monkeypatch, host: str) -> None:
    monkeypatch.setenv(DEMO_SECRET_ENV, SECRET)
    result = runner.invoke(app, ["serve", "--public-demo", "--host", host])
    assert result.exit_code == 2
    assert SECRET not in result.output


def test_public_demo_rejects_short_secret(monkeypatch) -> None:
    monkeypatch.setenv(DEMO_SECRET_ENV, "too-short")
    result = runner.invoke(app, ["serve", "--public-demo"])
    assert result.exit_code == 2
    assert "too-short" not in result.output


def test_port_in_use_is_a_usage_error(monkeypatch) -> None:
    monkeypatch.setenv(DEMO_SECRET_ENV, SECRET)
    with socket.socket() as busy:
        busy.bind(("127.0.0.1", 0))
        busy.listen()
        port = busy.getsockname()[1]
        result = runner.invoke(app, ["serve", "--public-demo", "--port", str(port)])
    assert result.exit_code == 2
    assert "cannot listen on" in result.output
    assert SECRET not in result.output


def test_unreachable_server_is_a_connectivity_error() -> None:
    with socket.socket() as s:  # bound but not listening: connections are refused
        s.bind(("127.0.0.1", 0))
        url = f"ws://127.0.0.1:{s.getsockname()[1]}"
        result = runner.invoke(app, ["probe", "join", "123456", "--server", url])
    assert result.exit_code == 4


def test_tracebacks_never_show_locals() -> None:
    assert app.pretty_exceptions_show_locals is False


def test_piped_answer_is_refused(tmp_path: Path) -> None:
    (tmp_path / "f").write_bytes(b"x")
    for args in (["send", str(tmp_path / "f")], ["receive", "123456"]):
        result = runner.invoke(app, args, input="y\n")
        assert result.exit_code == 2
        assert "interactive terminal" in result.output


def test_errors_cannot_control_the_terminal(capsys) -> None:
    """Defence in depth: an error text that contains untrusted characters is made harmless."""

    async def fail() -> None:
        raise ProtocolError("bad \x1b[2J\x07\u202e\ntext")

    with pytest.raises(typer.Exit) as caught:
        cli._run(fail())
    assert caught.value.exit_code == 5
    assert capsys.readouterr().err == "error: bad ?[2J???text\n"


def test_ctrl_c_after_saving_tells_where_the_file_is(monkeypatch, capsys, tmp_path) -> None:
    saved = tmp_path / "demo.bin"

    async def join(*_: object) -> SimpleNamespace:
        return SimpleNamespace(kind="direct")

    async def receive(*_: object, on_saved, **__: object) -> None:
        on_saved(saved)
        raise KeyboardInterrupt

    monkeypatch.setattr(cli, "_require_terminal", lambda: None)
    monkeypatch.setattr("pyvault.transport.join_session", join)
    monkeypatch.setattr("pyvault.peer_transfer.receive_file", receive)
    with pytest.raises(typer.Exit) as caught:
        cli.receive("123-456", out=tmp_path)
    assert caught.value.exit_code == 130
    output = capsys.readouterr()
    assert str(saved) in output.out + output.err
