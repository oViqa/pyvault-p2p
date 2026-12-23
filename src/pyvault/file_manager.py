"""Disk side of a transfer: read one file in chunks, write one file safely.

Security invariants:
* At most one chunk (64 KiB) is read or written at a time. SHA-256 is computed on the way.
* A received name is only ever used as a plain file name inside the chosen folder.
* Data goes to a new, private ``.part`` file. The final name appears only after verification,
  and an existing file is never overwritten.
* Cleanup deletes only the ``.part`` file that this object created.

Functions here block, so the session layer calls them in a worker thread.
"""

from __future__ import annotations

import contextlib
import hashlib
import os
import re
import secrets
import shutil
import stat
import unicodedata
from io import BufferedWriter
from pathlib import Path

from .config import CHUNK_SIZE, MAX_PAYLOAD_BYTES
from .exceptions import FileSafetyError

MAX_NAME_BYTES = 240  # leaves room for "_" and " (99)" under the usual limit of 255
MAX_NAME_ATTEMPTS = 100
FREE_SPACE_MARGIN = 16 * 2**20

_FORBIDDEN = frozenset('/\\<>:"|?*')
# Control, invisible/bidirectional formatting, surrogate, line and paragraph separators: they can
# break a terminal or make "exe.txt" look like something else.
_FORBIDDEN_CATEGORIES = frozenset({"Cc", "Cf", "Cs", "Zl", "Zp"})
# Characters of other categories that look like nothing at all: Hangul fillers, blank Braille,
# combining grapheme joiner.
_BLANK = frozenset("\u115f\u1160\u3164\uffa0\u2800\u034f")
_PADDING = re.compile(r"\s{3}")  # "bill.pdf          .exe" hides the real extension
_WINDOWS_DEVICES = frozenset(
    {"CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$"}
    | {f"{port}{n}" for port in ("COM", "LPT") for n in "123456789¹²³"}
)


def check_name(name: str) -> str:
    """Accept only a plain file name that is safe on Linux and on Windows."""
    if not name or name in (".", "..") or name[-1] == "." or name[-1].isspace():
        raise FileSafetyError("unsafe file name")
    forbidden = _FORBIDDEN | _BLANK
    if any(c in forbidden or unicodedata.category(c) in _FORBIDDEN_CATEGORIES for c in name):
        raise FileSafetyError("file name contains a forbidden character")
    if _PADDING.search(name):
        raise FileSafetyError("file name contains too many spaces in a row")
    if name.split(".")[0].rstrip(" ").upper() in _WINDOWS_DEVICES:
        raise FileSafetyError("file name is reserved by Windows")
    if len(name.encode("utf-8")) > MAX_NAME_BYTES:
        raise FileSafetyError("file name is too long")
    return name


def chunk_count(size: int) -> int:
    return (size + CHUNK_SIZE - 1) // CHUNK_SIZE


def _reason(exc: OSError) -> str:
    return exc.strerror or type(exc).__name__


# ---------------------------------------------------------------- sending


class SourceFile:
    """One regular file, read once from start to end."""

    def __init__(self, path: Path) -> None:
        self.name = check_name(path.name)
        try:
            # Checked before opening: opening a named pipe would block.
            if not stat.S_ISREG(path.stat().st_mode):
                raise FileSafetyError("only a regular file can be sent")
            self._file = path.open("rb")
        except OSError as exc:
            raise FileSafetyError(f"cannot open the file: {_reason(exc)}") from exc
        info = os.fstat(self._file.fileno())
        self.size = info.st_size
        self._mtime = info.st_mtime_ns
        self._left = self.size
        self._hash = hashlib.sha256()
        if not stat.S_ISREG(info.st_mode) or self.size > MAX_PAYLOAD_BYTES:
            self.close()
            raise FileSafetyError("not a regular file, or larger than 64 GiB")

    def read_chunk(self) -> bytes:
        """The next chunk, or b"" at the end. Fails if the file changed since it was opened."""
        want = min(CHUNK_SIZE, self._left)
        try:
            data = self._file.read(want) if want else b""
            if not want:
                info = os.fstat(self._file.fileno())
                if (info.st_size, info.st_mtime_ns) != (self.size, self._mtime):
                    raise FileSafetyError("the file changed while it was being sent")
        except OSError as exc:
            raise FileSafetyError(f"cannot read the file: {_reason(exc)}") from exc
        if len(data) != want:
            raise FileSafetyError("the file changed while it was being sent")
        self._left -= want
        self._hash.update(data)
        return data

    def digest(self) -> str:
        return self._hash.hexdigest()

    def close(self) -> None:
        self._file.close()


# ---------------------------------------------------------------- receiving


def prepare_folder(folder: Path) -> Path:
    """Create the output folder if needed. Called before pairing, so mistakes show up early."""
    try:
        folder.mkdir(parents=True, exist_ok=True)
        folder = folder.resolve(strict=True)
    except OSError as exc:
        raise FileSafetyError(f"cannot use the output folder: {_reason(exc)}") from exc
    if not os.access(folder, os.W_OK | os.X_OK):
        raise FileSafetyError("the output folder is not writable")
    return folder


def _private(path: str, flags: int) -> int:
    return os.open(path, flags, 0o600)


class PartFile:
    """A private temporary file that becomes the final file only through ``publish``.

    The constructor only checks the name. ``create`` is the first call that touches the disk, so
    its caller already holds the object and can always call ``discard``.
    """

    def __init__(self, folder: Path, name: str, size: int) -> None:
        self._name = check_name(name)
        # A peer must not plant hidden configuration files, or a name like "-rf" that a later
        # shell command would read as an option.
        if self._name[0] in ".-":
            self._name = "_" + self._name
        self._folder = folder
        self._size = size
        self._file: BufferedWriter | None = None
        self.published: Path | None = None
        self._hash = hashlib.sha256()
        self._path = folder / f".pyvault-{secrets.token_hex(8)}.part"
        self._owned = False

    def create(self) -> None:
        try:
            if shutil.disk_usage(self._folder).free < self._size + FREE_SPACE_MARGIN:
                raise FileSafetyError("not enough free disk space")
            self._file = open(self._path, "xb", opener=_private)
            self._owned = True
        except OSError as exc:
            raise FileSafetyError(f"cannot create the file: {_reason(exc)}") from exc

    def _opened(self) -> BufferedWriter:
        if self._file is None:
            raise FileSafetyError("the temporary file is not open")
        return self._file

    def write(self, data: bytes) -> None:
        try:
            self._opened().write(data)
        except OSError as exc:
            raise FileSafetyError(f"cannot write the file: {_reason(exc)}") from exc
        self._hash.update(data)

    def digest(self) -> str:
        return self._hash.hexdigest()

    def publish(self) -> Path:
        """Flush to disk, then give the file its final name. Call only after verification."""
        file = self._opened()
        try:
            file.flush()
            os.fsync(file.fileno())
            file.close()
            for target in self._candidates():
                try:
                    _move_no_clobber(self._path, target)
                except FileExistsError:
                    continue
                self._owned = False
                self.published = target
                return target
        except OSError as exc:
            raise FileSafetyError(f"cannot save the file: {_reason(exc)}") from exc
        raise FileSafetyError("too many files with the same name")

    def _candidates(self) -> list[Path]:
        stem, suffix = os.path.splitext(self._name)
        names = [self._name, *(f"{stem} ({n}){suffix}" for n in range(1, MAX_NAME_ATTEMPTS))]
        return [self._folder / n for n in names]

    def discard(self) -> None:
        """Delete the temporary file, if it was not published."""
        if self._file is not None:
            with contextlib.suppress(OSError):  # closing flushes, which fails on a full disk
                self._file.close()
        if self._owned:
            with contextlib.suppress(OSError):
                self._path.unlink(missing_ok=True)
                self._owned = False


def _move_no_clobber(source: Path, target: Path) -> None:
    """Rename, but raise FileExistsError if ``target`` exists (even as a broken symlink)."""
    if os.name == "nt":
        os.rename(source, target)  # on Windows this never replaces an existing file
        return
    try:
        os.link(source, target)
    except FileExistsError:
        raise
    except OSError:  # no hard links here (FAT, some mounts): reserve the name, then replace it
        os.close(os.open(target, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
        try:
            os.replace(source, target)
        except OSError:
            with contextlib.suppress(OSError):
                target.unlink()
            raise
        return
    with contextlib.suppress(OSError):
        source.unlink()
