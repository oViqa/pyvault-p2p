"""Opt-in history: small, private, and harmless when it is broken."""

from __future__ import annotations

import os
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import pytest
from typer.testing import CliRunner

from pyvault import cli, history
from pyvault.cli import app
from pyvault.history import HistoryError, Record

runner = CliRunner()
posix = pytest.mark.skipif(sys.platform == "win32", reason="POSIX permissions")


@pytest.fixture(autouse=True)
def folder(monkeypatch, tmp_path: Path) -> Path:
    """No test may touch the history of the person who runs the tests."""
    monkeypatch.setenv(history.DATA_DIR_ENV, str(tmp_path / "data"))
    return tmp_path / "data"


def record(size: int | None = 1, **changes) -> Record:
    fields = {"direction": "sent", "result": "ok", "path": "direct", "duration_ms": 1500}
    return Record(**{"finished_at": 1_766_500_000, "size": size, **fields, **changes})


def edit(folder: Path, *statements: str) -> None:
    with closing(sqlite3.connect(folder / history.FILE_NAME)) as db, db:
        for statement in statements:
            db.execute(statement)


# ---------------------------------------------------------------- normal use


def test_newest_first_and_bounded() -> None:
    for size in range(history.MAX_LIST + 5):
        history.add(record(size))
    assert [r.size for r in history.latest(3)] == [104, 103, 102]
    assert len(history.latest(10**9)) == history.MAX_LIST
    assert history.latest(-1) == []


def test_unknown_size_and_duration() -> None:
    history.add(record(None, result="declined", duration_ms=None))
    assert history.latest(1) == [record(None, result="declined", duration_ms=None)]


def test_old_records_are_pruned(monkeypatch) -> None:
    monkeypatch.setattr(history, "MAX_ROWS", 3)
    for size in range(5):
        history.add(record(size))
    assert history.count() == 3
    assert [r.size for r in history.latest(10)] == [4, 3, 2]


def test_the_table_has_only_the_promised_columns(folder: Path) -> None:
    history.add(record())
    with closing(sqlite3.connect(folder / history.FILE_NAME)) as db:
        columns = {row[1] for row in db.execute("PRAGMA table_info(transfers)")}
    promised = {"id", "finished_at", "direction", "result", "size", "path", "duration_ms"}
    assert columns == promised


@pytest.mark.parametrize(
    "bad",
    [
        {"direction": "/home/user/file"},
        {"result": "error text from the peer"},
        {"path": "192.168.1.20"},
        {"size": -1},
        {"size": True},
        {"finished_at": 2**60},
        {"duration_ms": 1.5},
    ],
)
def test_free_text_cannot_be_recorded(bad: dict) -> None:
    with pytest.raises(ValueError):
        record(**bad)


def test_reading_does_not_create_a_database(folder: Path) -> None:
    assert (history.latest(5), history.count(), history.clear()) == ([], 0, 0)
    assert not folder.exists()


def test_sqlite_is_loaded_only_when_used() -> None:
    code = "import sys, pyvault.cli; sys.exit('sqlite3' in sys.modules)"
    assert subprocess.run([sys.executable, "-c", code], check=False).returncode == 0


# ---------------------------------------------------------------- location and permissions


def test_default_locations(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    base = tmp_path / "base"
    linux, windows = tmp_path / ".local" / "share", tmp_path / "AppData" / "Local"
    assert history.data_dir({"XDG_DATA_HOME": str(base)}, windows=False) == base / "pyvault"
    assert history.data_dir({"LOCALAPPDATA": str(base)}, windows=True) == base / "pyvault"
    assert history.data_dir({}, windows=False) == linux / "pyvault"
    assert history.data_dir({}, windows=True) == windows / "pyvault"
    assert history.data_dir({"XDG_DATA_HOME": "relative"}, windows=False) == linux / "pyvault"
    with pytest.raises(HistoryError, match="absolute"):
        history.data_dir({history.DATA_DIR_ENV: "relative"})


@posix
def test_private_from_creation(folder: Path, monkeypatch) -> None:
    seen = []
    connect = sqlite3.connect

    def spy(file, **options):
        seen.append(((folder.stat().st_mode & 0o777), (file.stat().st_mode & 0o777)))
        return connect(file, **options)

    monkeypatch.setattr(sqlite3, "connect", spy)
    old = os.umask(0)
    try:
        history.add(record())
    finally:
        os.umask(old)
    assert seen == [(0o700, 0o600)]  # already private before SQLite writes anything
    assert (folder / history.FILE_NAME).stat().st_mode & 0o777 == 0o600


@posix
@pytest.mark.parametrize(("name", "mode"), [("", 0o777), (history.FILE_NAME, 0o644)])
def test_shared_history_is_refused(folder: Path, name: str, mode: int) -> None:
    history.add(record())
    (folder / name).chmod(mode)
    with pytest.raises(HistoryError, match="other users"):
        history.add(record())


@posix
def test_symbolic_link_is_refused(folder: Path, tmp_path: Path) -> None:
    folder.mkdir(mode=0o700)
    target = tmp_path / "target"
    target.touch(0o600)
    (folder / history.FILE_NAME).symlink_to(target)
    with pytest.raises(HistoryError, match="regular file"):
        history.add(record())
    assert target.stat().st_size == 0


# ---------------------------------------------------------------- broken databases


def _garbage(folder: Path) -> None:
    (folder / history.FILE_NAME).write_bytes(b"\x00garbage" * 1000)


def _broken_page(folder: Path) -> None:
    file = folder / history.FILE_NAME
    data = bytearray(file.read_bytes())
    data[4096:] = b"\xff" * (len(data) - 4096)
    file.write_bytes(data)


BROKEN = {
    "garbage": (_garbage, "damaged"),
    "broken page": (_broken_page, "damaged"),
    "newer": (lambda f: edit(f, "PRAGMA user_version = 2"), "newer version"),
    "foreign": (lambda f: edit(f, "PRAGMA application_id = 7"), "another program"),
    "no table": (lambda f: edit(f, "DROP TABLE transfers"), "damaged"),
}


@pytest.mark.parametrize("kind", BROKEN)
@pytest.mark.parametrize("command", ["list", "clear"])
def test_broken_database_gives_a_message(folder: Path, kind: str, command: str) -> None:
    history.add(record())
    damage, message = BROKEN[kind]
    damage(folder)
    before = (folder / history.FILE_NAME).read_bytes()
    result = runner.invoke(app, ["history", command], input="y\n")
    assert result.exit_code == 7
    assert message in result.output
    assert "Traceback" not in result.output
    assert (folder / history.FILE_NAME).read_bytes() == before  # never replaced or repaired


def test_edited_text_is_not_printed(folder: Path) -> None:
    history.add(record())
    edit(folder, "UPDATE transfers SET result = char(27) || '[31mhello'")
    result = runner.invoke(app, ["history", "list"])
    assert result.exit_code == 7
    assert "hello" not in result.output and "\x1b" not in result.output


def test_locked_database(folder: Path, monkeypatch) -> None:
    history.add(record())
    monkeypatch.setattr(history, "BUSY_TIMEOUT_S", 0.05)
    with closing(sqlite3.connect(folder / history.FILE_NAME, isolation_level=None)) as db:
        db.execute("BEGIN IMMEDIATE")
        with pytest.raises(HistoryError, match="busy"):
            history.add(record())


@pytest.mark.parametrize("error", [HistoryError("broken"), RuntimeError("x"), KeyboardInterrupt()])
def test_a_failing_history_only_warns(monkeypatch, capsys, error: BaseException) -> None:
    def fail(_: Record) -> None:
        raise error

    async def transfer() -> None:
        attempt.path = "direct"
        attempt.done = True

    monkeypatch.setattr(history, "add", fail)
    attempt = cli._Attempt()
    cli._run_transfer(transfer(), attempt, "sent", keep=True)
    assert "warning: this transfer is not in the history" in capsys.readouterr().err


# ---------------------------------------------------------------- commands


def test_list_command() -> None:
    history.add(record(123, result="failed", path="relay"))
    history.add(record(None, direction="received", result="declined", duration_ms=None))
    result = runner.invoke(app, ["history", "list"])
    assert result.exit_code == 0
    _, newest, oldest = result.output.splitlines()
    assert newest.split()[2:] == ["received", "declined", "direct", "-", "-"]
    assert oldest.split() == ["2025-12-23", "14:26:40", "sent", "failed", "relay", "123", "1.5"]
    assert len(runner.invoke(app, ["history", "list", "--limit", "1"]).output.splitlines()) == 2


@pytest.mark.parametrize("limit", ["0", "101", "x"])
def test_list_limit_is_checked(limit: str) -> None:
    assert runner.invoke(app, ["history", "list", "--limit", limit]).exit_code == 2


@pytest.mark.parametrize(("answer", "code", "left"), [("y\n", 0, 0), ("\n", 3, 2), ("", 3, 2)])
def test_clear_asks_first(answer: str, code: int, left: int) -> None:
    history.add(record())
    history.add(record())
    assert runner.invoke(app, ["history", "clear"], input=answer).exit_code == code
    assert history.count() == left


def test_cleared_records_are_overwritten(folder: Path) -> None:
    history.add(record(result="unconfirmed"))
    file = folder / history.FILE_NAME
    assert b"unconfirmed" in file.read_bytes()
    assert history.clear() == 1
    assert b"unconfirmed" not in file.read_bytes()


def test_commands_without_a_database(folder: Path) -> None:
    for command in ("list", "clear"):
        result = runner.invoke(app, ["history", command])
        assert result.exit_code == 0 and "history is empty" in result.output
    assert not folder.exists()
