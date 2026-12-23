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


@pytest.mark.parametrize("name", ["a", "report v2.pdf", "été.txt", "تقرير.pdf", ".env", "a..b"])
def test_normal_names_accepted(name: str) -> None:
    assert check_name(name) == name


@pytest.mark.parametrize(
    "name",
    ["", ".", "..", "../x", "a/b", "a\\b", "/etc/passwd", "C:x", "x:stream", "a\0b", "a\nb"]
    + ["a\x1b[2Jb", "x\u202etxt.exe", "x\u200b", "\ud800", "a\u2028b", "x.", "x ", "a?", "a*"]
    + ["NUL", "con.txt", "Com1.log", "LPT¹", "aux .txt", "x" * 241, "é" * 121],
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


def test_source_must_be_an_existing_regular_file(tmp_path: Path) -> None:
    for path in (tmp_path, tmp_path / "missing"):
        with pytest.raises(FileSafetyError):
            SourceFile(path)


@posix
def test_named_pipe_does_not_block(tmp_path: Path) -> None:
    os.mkfifo(tmp_path / "pipe")
    with pytest.raises(FileSafetyError, match="regular"):
        SourceFile(tmp_path / "pipe")


def _publish(folder: Path, name: str, data: bytes) -> Path:
    part = PartFile(folder, name, len(data))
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


def test_discard_deletes_only_an_unpublished_part(tmp_path: Path) -> None:
    part = PartFile(tmp_path, "a", 1)
    part.discard()
    assert not list(tmp_path.iterdir())
    part = PartFile(tmp_path, "b", 0)
    final = part.publish()
    part.discard()
    assert final.exists()


def test_free_space_is_checked_first(tmp_path: Path) -> None:
    with pytest.raises(FileSafetyError, match="disk space"):
        PartFile(tmp_path, "a", 2**60)
    assert not list(tmp_path.iterdir())


def test_output_folder(tmp_path: Path) -> None:
    assert prepare_folder(tmp_path / "a" / "b").is_dir()
    (tmp_path / "file").write_bytes(b"")
    with pytest.raises(FileSafetyError):
        prepare_folder(tmp_path / "file")
