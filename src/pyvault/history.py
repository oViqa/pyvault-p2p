"""Opt-in local history of transfers, in a small SQLite file.

Privacy: a record holds when, which direction, how it ended, how big, direct or relay, and how
long. There is no column for anything else. File names are left out because they often say what
a file is about, and the SHA-256 because it lets anyone who has a copy of a file prove that it
was transferred.

Nothing here runs unless the user passes ``--history`` or runs ``pyvault history``. The calls
block, so they must stay off the event loop. sqlite3 is imported on first use, because every
transfer process has a memory limit and most of them never need it.
"""

from __future__ import annotations

import contextlib
import os
import stat
import sys
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .exceptions import ExitCode, PyVaultError

if TYPE_CHECKING:
    import sqlite3

DATA_DIR_ENV = "PYVAULT_DATA_DIR"
FILE_NAME = "history.db"
APPLICATION_ID = 0x50565032  # "PVP2": tells our file from any other SQLite database
SCHEMA_VERSION = 1
MAX_ROWS = 1_000
MAX_LIST = 100
BUSY_TIMEOUT_S = 3.0  # sender and receiver may share one computer, and so one database

DIRECTIONS = ("sent", "received")
RESULTS = ("ok", "declined", "failed", "unconfirmed", "cancelled")
PATHS = ("direct", "relay")

_SCHEMA = """
CREATE TABLE transfers (
    id INTEGER PRIMARY KEY,
    finished_at INTEGER NOT NULL,
    direction TEXT NOT NULL,
    result TEXT NOT NULL,
    size INTEGER,
    path TEXT NOT NULL,
    duration_ms INTEGER
)
"""


class HistoryError(PyVaultError):
    """The history cannot be used. It never affects a transfer."""

    exit_code = ExitCode.IO


@dataclass(frozen=True)
class Record:
    finished_at: int  # UTC, seconds since 1970
    direction: str
    result: str
    size: int | None  # None: the receiver was never told the size
    path: str
    duration_ms: int | None  # None: no file data was exchanged

    def __post_init__(self) -> None:
        """Also run on rows that are read back, so an edited database cannot inject text."""
        if (
            self.direction not in DIRECTIONS
            or self.result not in RESULTS
            or self.path not in PATHS
            or not _is_count(self.finished_at)
            or not (self.size is None or _is_count(self.size))
            or not (self.duration_ms is None or _is_count(self.duration_ms))
        ):
            raise ValueError("invalid history record")

    @property
    def time(self) -> str:
        return datetime.fromtimestamp(self.finished_at, UTC).strftime("%Y-%m-%d %H:%M:%S")


def _is_count(value: object) -> bool:
    return type(value) is int and 0 <= value < 2**37  # 128 GiB; as a time, the year 6325


# ---------------------------------------------------------------- location


def data_dir(env: Mapping[str, str] = os.environ, windows: bool = sys.platform == "win32") -> Path:
    """$PYVAULT_DATA_DIR, else the usual per-user place of the platform."""
    if override := env.get(DATA_DIR_ENV):
        if not Path(override).is_absolute():
            raise HistoryError(f"{DATA_DIR_ENV} must be an absolute path")
        return Path(override)
    base = Path(env.get("LOCALAPPDATA" if windows else "XDG_DATA_HOME", ""))
    if not base.is_absolute():  # unset or relative; the XDG specification ignores relative ones
        try:
            home = Path.home()
        except RuntimeError:
            raise HistoryError(f"no home folder found; set {DATA_DIR_ENV}") from None
        base = home / "AppData" / "Local" if windows else home / ".local" / "share"
    return base / "pyvault"


def _check_private(path: Path, forbidden: int) -> None:
    """POSIX only: on Windows the per-user folder is protected by its inherited ACL."""
    if sys.platform != "win32":
        info = path.stat()
        if info.st_uid != os.getuid() or info.st_mode & forbidden:
            raise HistoryError("the history is accessible to other users; fix its permissions")


def _prepare(create: bool) -> Path | None:
    """The database file with safe permissions, or None if it does not exist."""
    folder = data_dir()
    file = folder / FILE_NAME
    try:
        if create:
            folder.parent.mkdir(parents=True, exist_ok=True)
            folder.mkdir(mode=0o700, exist_ok=True)
            # SQLite would create the file with the default permissions, so create it first.
            with contextlib.suppress(FileExistsError):
                os.close(os.open(file, os.O_CREAT | os.O_EXCL | os.O_RDWR, 0o600))
        try:
            info = file.lstat()
        except FileNotFoundError:
            return None
        if not stat.S_ISREG(info.st_mode):
            raise HistoryError("the history is not a regular file")
        _check_private(folder, 0o022)
        _check_private(file, 0o077)
    except OSError as exc:
        raise HistoryError(f"cannot open the history: {exc.strerror or 'I/O error'}") from exc
    return file


# ---------------------------------------------------------------- database


_DAMAGED = "the history file is damaged; delete it to start again: {}"
# SQLITE_PERM, BUSY, LOCKED, READONLY, IOERR, FULL, CANTOPEN
_UNAVAILABLE = {3, 5, 6, 8, 10, 13, 14}


def _shown(path: Path) -> str:
    """The path without characters that could control the terminal."""
    return "".join(c if c.isprintable() else "?" for c in str(path))


@contextmanager
def _transaction(create: bool) -> Iterator[sqlite3.Connection | None]:
    """One write transaction on a checked database, or None if there is no database."""
    file = _prepare(create)
    if file is None:
        yield None
        return
    import sqlite3

    try:
        # isolation_level=None: BEGIN and COMMIT are explicit.
        db = sqlite3.connect(file, timeout=BUSY_TIMEOUT_S, isolation_level=None)
        try:
            db.execute("PRAGMA secure_delete = ON")  # overwrite deleted rows with zeros
            db.execute("BEGIN IMMEDIATE")
            _check_schema(db, file)
            yield db
            db.execute("COMMIT")
        finally:
            db.close()  # rolls back if there was no COMMIT
    except (sqlite3.Error, ValueError) as exc:
        # The low byte is the primary result code; Python's own errors have none.
        if (getattr(exc, "sqlite_errorcode", 0) & 0xFF) in _UNAVAILABLE:
            raise HistoryError("the history is busy, read-only, or the disk is full") from exc
        raise HistoryError(_DAMAGED.format(_shown(file))) from exc


def _pragma(db: sqlite3.Connection, name: str) -> Any:
    return db.execute(f"PRAGMA {name}").fetchone()[0]


def _check_schema(db: sqlite3.Connection, file: Path) -> None:
    application, version = _pragma(db, "application_id"), _pragma(db, "user_version")
    if (application, version) == (0, 0) and not _pragma(db, "schema_version"):  # a new, empty file
        db.execute(_SCHEMA)
        db.execute(f"PRAGMA application_id = {APPLICATION_ID}")
        db.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
    elif application != APPLICATION_ID:
        raise HistoryError(f"this file belongs to another program: {_shown(file)}")
    elif version > SCHEMA_VERSION:
        raise HistoryError("the history was written by a newer version of PyVault")
    elif version != SCHEMA_VERSION:
        raise HistoryError(_DAMAGED.format(_shown(file)))


def add(record: Record) -> None:
    """Store one record and drop the oldest ones above MAX_ROWS."""
    with _transaction(create=True) as db:
        if db is None:
            raise HistoryError("the history file was removed while it was being opened")
        db.execute(
            "INSERT INTO transfers (finished_at, direction, result, size, path, duration_ms)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (
                record.finished_at,
                record.direction,
                record.result,
                record.size,
                record.path,
                record.duration_ms,
            ),
        )
        db.execute(
            "DELETE FROM transfers WHERE id NOT IN"
            " (SELECT id FROM transfers ORDER BY id DESC LIMIT ?)",
            (MAX_ROWS,),
        )


def latest(limit: int) -> list[Record]:
    """The newest records first, at most MAX_LIST. Does not create a database."""
    with _transaction(create=False) as db:
        if db is None:
            return []
        rows = db.execute(
            "SELECT finished_at, direction, result, size, path, duration_ms"
            " FROM transfers ORDER BY id DESC LIMIT ?",
            (max(0, min(limit, MAX_LIST)),),
        )
        return [Record(*row) for row in rows]


def count() -> int:
    with _transaction(create=False) as db:
        return 0 if db is None else int(db.execute("SELECT count(*) FROM transfers").fetchone()[0])


def clear() -> int:
    """Delete every record and return how many there were. The empty database stays."""
    with _transaction(create=False) as db:
        return 0 if db is None else db.execute("DELETE FROM transfers").rowcount
