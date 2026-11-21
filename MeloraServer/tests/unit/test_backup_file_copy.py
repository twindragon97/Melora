"""Pruebas de la copia sincrónica de ficheros de una copia de seguridad (M25 P2c)."""

from __future__ import annotations

import os
import stat
from pathlib import Path

import pytest

from melora.backup import file_copy
from melora.backup.database_dump import BackupError
from melora.backup.file_copy import copy_backup_files

posix_only = pytest.mark.skipif(os.name == "nt", reason="los modos POSIX no se reflejan en Windows")


def _write(path: Path, content: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)


@pytest.fixture
def volumes(tmp_path: Path) -> tuple[Path, Path, Path]:
    media = tmp_path / "media"
    artwork = tmp_path / "artwork"
    destination = tmp_path / "partial"
    destination.mkdir()
    _write(media / "ab" / "track.mp3", b"12345")
    _write(media / "top.flac", b"123")
    _write(media / ".tmp-orphan", b"zzzz")
    _write(artwork / "b0" / "hash1" / "original.jpg", b"1234567")
    _write(artwork / "b0" / "hash1" / "cover.webp", b"nope")
    _write(artwork / "b0" / "hash1" / ".tmp-original.jpg", b"nope")
    _write(artwork / ".tmp" / "x" / "original.jpg", b"nope")
    _write(artwork / "avatars" / "original.png", b"nope-artwork-filter")
    _write(artwork / "avatars" / "user.webp", b"12")
    _write(artwork / "avatars" / ".tmp-user", b"nope")
    return media, artwork, destination


def _copy(volumes: tuple[Path, Path, Path], **kwargs):
    media, artwork, destination = volumes
    return copy_backup_files(
        media_root=media, artwork_root=artwork, destination=destination, **kwargs
    )


def _relative_files(root: Path) -> set[str]:
    return {p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file()}


def test_filters_and_destinations(volumes: tuple[Path, Path, Path]) -> None:
    _copy(volumes)
    destination = volumes[2]
    assert _relative_files(destination / "media") == {"ab/track.mp3", "top.flac"}
    assert _relative_files(destination / "artwork") == {"b0/hash1/original.jpg"}
    assert _relative_files(destination / "avatars") == {"original.png", "user.webp"}
    assert not (destination / "artwork" / "avatars").exists()


def test_counts_and_bytes_per_set(volumes: tuple[Path, Path, Path]) -> None:
    copied = _copy(volumes)
    assert (copied.media.files, copied.media.bytes) == (2, 8)
    assert (copied.artwork.files, copied.artwork.bytes) == (1, 7)
    assert (copied.avatars.files, copied.avatars.bytes) == (2, 21)
    assert copied.media.vanished == copied.artwork.vanished == copied.avatars.vanished == ()


def test_content_is_preserved(volumes: tuple[Path, Path, Path]) -> None:
    _copy(volumes)
    assert (volumes[2] / "artwork" / "b0" / "hash1" / "original.jpg").read_bytes() == b"1234567"


@posix_only
def test_modes_are_0600_for_files_and_0700_for_every_directory(
    volumes: tuple[Path, Path, Path],
) -> None:
    _copy(volumes)
    destination = volumes[2]
    for subtree in ("media", "artwork", "avatars"):
        for path in [destination / subtree, *(destination / subtree).rglob("*")]:
            mode = stat.S_IMODE(path.stat().st_mode)
            expected = 0o600 if path.is_file() else 0o700
            assert mode == expected, f"{path}: {mode:o}"
    assert (destination / "artwork" / "b0").is_dir()
    assert (destination / "artwork" / "b0" / "hash1").is_dir()


def test_missing_media_root_fails(tmp_path: Path) -> None:
    (tmp_path / "artwork").mkdir()
    (tmp_path / "partial").mkdir()
    with pytest.raises(BackupError, match="no-media.*no puede continuar"):
        copy_backup_files(
            media_root=tmp_path / "no-media",
            artwork_root=tmp_path / "artwork",
            destination=tmp_path / "partial",
        )


def test_missing_artwork_root_fails(tmp_path: Path) -> None:
    (tmp_path / "media").mkdir()
    (tmp_path / "partial").mkdir()
    with pytest.raises(BackupError, match="no-artwork.*no puede continuar"):
        copy_backup_files(
            media_root=tmp_path / "media",
            artwork_root=tmp_path / "no-artwork",
            destination=tmp_path / "partial",
        )


def test_missing_avatars_directory_is_not_an_error(tmp_path: Path) -> None:
    (tmp_path / "media").mkdir()
    (tmp_path / "artwork").mkdir()
    (tmp_path / "partial").mkdir()
    copied = copy_backup_files(
        media_root=tmp_path / "media",
        artwork_root=tmp_path / "artwork",
        destination=tmp_path / "partial",
    )
    assert (copied.avatars.files, copied.avatars.bytes, copied.avatars.vanished) == (0, 0, ())


def _symlink_or_skip(link: Path, target: Path) -> None:
    try:
        link.symlink_to(target)
    except (OSError, NotImplementedError) as error:
        pytest.skip(f"no se pueden crear enlaces simbólicos aquí: {error}")


def test_symlinked_file_fails_closed(
    volumes: tuple[Path, Path, Path], tmp_path: Path
) -> None:
    outside = tmp_path / "secret.txt"
    outside.write_bytes(b"host secret")
    _symlink_or_skip(volumes[0] / "link.txt", outside)
    with pytest.raises(BackupError, match="link.txt"):
        _copy(volumes)


def test_symlinked_directory_fails_closed(
    volumes: tuple[Path, Path, Path], tmp_path: Path
) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    _symlink_or_skip(volumes[1] / "linked-dir", outside)
    with pytest.raises(BackupError, match="linked-dir"):
        _copy(volumes)


def test_vanished_file_is_tolerated_and_recorded(
    volumes: tuple[Path, Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    original_open = file_copy._open_source

    def open_after_deleting(path: Path) -> int:
        if path.name == "track.mp3":
            path.unlink()
        return original_open(path)

    monkeypatch.setattr(file_copy, "_open_source", open_after_deleting)
    copied = _copy(volumes)
    assert copied.media.vanished == ("ab/track.mp3",)
    assert (copied.media.files, copied.media.bytes) == (1, 3)
    assert not (volumes[2] / "media" / "ab" / "track.mp3").exists()


def test_other_os_error_on_open_fails(
    volumes: tuple[Path, Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    def deny(path: Path) -> int:
        raise PermissionError("denegado")

    monkeypatch.setattr(file_copy, "_open_source", deny)
    with pytest.raises(BackupError) as caught:
        _copy(volumes)
    assert isinstance(caught.value.__cause__, PermissionError)


def test_stop_flag_after_first_file_copies_exactly_one(
    volumes: tuple[Path, Path, Path],
) -> None:
    calls = 0

    def stop_after_first() -> bool:
        nonlocal calls
        calls += 1
        return calls > 1

    copied = _copy(volumes, should_stop=stop_after_first)
    assert copied.media.files == 1
    assert copied.artwork.files == 0
    assert copied.avatars.files == 0
    assert len(_relative_files(volumes[2])) == 1
