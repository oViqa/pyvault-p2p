"""Disk safety: names, changing sources, private temporary files, no overwriting."""

from __future__ import annotations

import errno
import hashlib
import os
import sys
from pathlib import Path

import pytest

from pyvault import file_manager as fm
from pyvault.config import CHUNK_SIZE
from pyvault.exceptions import FileSafetyError
from pyvault.file_manager import PartFile, SourceFile, check_name, prepare_folder

posix = pytest.mark.skipif(sys.platform == "win32", reason="POSIX only")


@pytest.mark.parametrize(
    "name",
    ["a", "report v2.pdf", "été.txt", "تقرير.pdf", ".env", "a..b"]
    + ["a\u202fPM.png", "note\u00a0: 1.txt".replace(":", ""), "\u2764\ufe0f.png", "a  b"],
)
def test_normal_names_accepted(name: str) -> None:
    assert check_name(name) == name


@pytest.mark.parametrize(
    "name",
    ["", ".", "..", "../x", "a/b", "a\\b", "/etc/passwd", "C:x", "x:stream", "a\0b", "a\nb"]
    + ["a\x1b[2Jb", "x\u202etxt.exe", "x\u200b", "\ud800", "a\u2028b", "x.", "x ", "a?", "a*"]
    + ["NUL", "con.txt", "Com1.log", "LPT¹", "aux .txt", "x" * 241, "é" * 121]
    # blank characters and padding that push the real extension out of sight
    + ["a\u3164b", "a\u115fb", "a\uffa0b", "a\u2800b", "a\u034fb", "x\u00a0"]
    + ["bill.pdf   .exe", "bill.pdf\u3000\u3000\u3000.exe"],
)
def test_unsafe_names_rejected(name: str) -> None:
    with pytest.raises(FileSafetyError):
        check_name(name)


def test_source_reads_bounded_chunks(tmp_path: Path) -> None:
    data = os.urandom(CHUNK_SIZE + 5)
    path = tmp_path / "f.bin"
    path.write_bytes(data)
    src = SourceFile(path)
    assert [len(src.read_chunk()) for _ in range(3)] == [CHUNK_SIZE, 5, 0]
    assert src.digest() == hashlib.sha256(data).hexdigest()
    src.close()


@pytest.mark.parametrize("new_size", [10, CHUNK_SIZE * 3])
def test_source_that_changes_is_refused(tmp_path: Path, new_size: int) -> None:
    path = tmp_path / "f.bin"
    path.write_bytes(bytes(CHUNK_SIZE * 2))
    src = SourceFile(path)
    src.read_chunk()
    os.truncate(path, new_size)
    with pytest.raises(FileSafetyError, match="changed"):
        while src.read_chunk():
            pass
    src.close()


def test_source_edited_in_place_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "f.bin"
    path.write_bytes(bytes(10))
    src = SourceFile(path)
    src.read_chunk()
    os.utime(path, ns=(1, 1))  # same size, other modification time
    with pytest.raises(FileSafetyError, match="changed"):
        src.read_chunk()
    src.close()


def test_source_must_be_an_existing_regular_file(tmp_path: Path) -> None:
    for path in (tmp_path, tmp_path / "missing"):
        with pytest.raises(FileSafetyError):
            SourceFile(path)


@posix
def test_named_pipe_does_not_block(tmp_path: Path) -> None:
    os.mkfifo(tmp_path / "pipe")
    with pytest.raises(FileSafetyError, match="regular"):
        SourceFile(tmp_path / "pipe")


def new_part(folder: Path, name: str, size: int) -> PartFile:
    part = PartFile(folder, name, size)
    part.create()
    return part


def _publish(folder: Path, name: str, data: bytes) -> Path:
    part = new_part(folder, name, len(data))
    part.write(data)
    return part.publish()


def test_publish_never_overwrites(tmp_path: Path) -> None:
    assert _publish(tmp_path, "a.txt", b"1").name == "a.txt"
    assert _publish(tmp_path, "a.txt", b"2").name == "a (1).txt"
    assert (tmp_path / "a.txt").read_bytes() == b"1"
    assert sorted(p.name for p in tmp_path.iterdir()) == ["a (1).txt", "a.txt"]


@posix
def test_publish_without_hard_links(tmp_path: Path, monkeypatch) -> None:
    def no_links(*_: object) -> None:
        raise OSError(errno.EPERM, "not supported")

    monkeypatch.setattr(fm.os, "link", no_links)
    test_publish_never_overwrites(tmp_path)


@posix
def test_publish_does_not_follow_a_symlink(tmp_path: Path) -> None:
    out = tmp_path / "out"
    out.mkdir()
    (out / "a.txt").symlink_to(tmp_path / "victim")
    assert _publish(out, "a.txt", b"x").name == "a (1).txt"
    assert not (tmp_path / "victim").exists()


@posix
def test_files_are_private(tmp_path: Path) -> None:
    assert _publish(tmp_path, "a.txt", b"x").stat().st_mode & 0o777 == 0o600


def test_hidden_names_are_made_visible(tmp_path: Path) -> None:
    assert _publish(tmp_path, ".bashrc", b"x").name == "_.bashrc"


def test_a_name_cannot_look_like_an_option(tmp_path: Path) -> None:
    assert _publish(tmp_path, "-rf", b"x").name == "_-rf"


def test_discard_deletes_only_an_unpublished_part(tmp_path: Path) -> None:
    part = new_part(tmp_path, "a", 1)
    part.discard()
    assert not list(tmp_path.iterdir())
    part = new_part(tmp_path, "b", 0)
    final = part.publish()
    part.discard()
    assert final.exists()


def test_real_write_and_save_errors(tmp_path: Path, monkeypatch) -> None:
    def full(*_: object) -> None:
        raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC))

    part = new_part(tmp_path, "a", 1)
    part.write(b"x")
    monkeypatch.setattr(fm.os, "fsync", full)
    with pytest.raises(FileSafetyError, match="cannot save"):
        part.publish()
    part.discard()
    assert part.published is None and not list(tmp_path.iterdir())


@posix
def test_failed_replace_removes_the_reserved_name(tmp_path: Path, monkeypatch) -> None:
    def refuse(*_: object) -> None:
        raise OSError(errno.EPERM, "not supported")

    monkeypatch.setattr(fm.os, "link", refuse)
    monkeypatch.setattr(fm.os, "replace", refuse)
    part = new_part(tmp_path, "a", 0)
    with pytest.raises(FileSafetyError):
        part.publish()
    part.discard()
    assert not list(tmp_path.iterdir())


def test_too_many_copies(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(fm, "MAX_NAME_ATTEMPTS", 2)
    _publish(tmp_path, "a", b"1")
    _publish(tmp_path, "a", b"2")
    part = new_part(tmp_path, "a", 0)
    with pytest.raises(FileSafetyError, match="too many"):
        part.publish()
    part.discard()
    assert sorted(p.name for p in tmp_path.iterdir()) == ["a", "a (1)"]


def test_free_space_is_checked_first(tmp_path: Path) -> None:
    with pytest.raises(FileSafetyError, match="disk space"):
        new_part(tmp_path, "a", 2**60)
    assert not list(tmp_path.iterdir())


def test_output_folder(tmp_path: Path) -> None:
    assert prepare_folder(tmp_path / "a" / "b").is_dir()
    (tmp_path / "file").write_bytes(b"")
    with pytest.raises(FileSafetyError):
        prepare_folder(tmp_path / "file")
