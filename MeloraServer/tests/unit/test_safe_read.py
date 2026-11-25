"""Lector endurecido comun (`melora.platform.safe_read`, D-396)."""

from __future__ import annotations

import os
import signal
import stat
from pathlib import Path

import pytest

from melora.platform import safe_read
from melora.platform.safe_read import NotARegularFileError, path_presence, read_regular_file_capped

LIMIT = 16


def test_a_missing_file_is_none(tmp_path: Path) -> None:
    assert read_regular_file_capped(tmp_path / "no-existe", LIMIT) is None


def test_a_file_exactly_at_the_cap_is_returned_whole(tmp_path: Path) -> None:
    (tmp_path / "f").write_bytes(b"a" * LIMIT)
    assert read_regular_file_capped(tmp_path / "f", LIMIT) == b"a" * LIMIT


def test_a_file_over_the_cap_returns_limit_plus_one_bytes(tmp_path: Path) -> None:
    (tmp_path / "f").write_bytes(b"a" * 1000)
    assert read_regular_file_capped(tmp_path / "f", LIMIT) == b"a" * (LIMIT + 1)


def test_a_directory_is_not_a_regular_file(tmp_path: Path) -> None:
    (tmp_path / "d").mkdir()
    with pytest.raises(NotARegularFileError):
        read_regular_file_capped(tmp_path / "d", LIMIT)


def test_a_symlink_is_not_followed(tmp_path: Path) -> None:
    (tmp_path / "real").write_bytes(b"x")
    try:
        (tmp_path / "link").symlink_to(tmp_path / "real")
    except (OSError, NotImplementedError):
        pytest.skip("este sistema no crea enlaces simbolicos")
    with pytest.raises(NotARegularFileError):
        read_regular_file_capped(tmp_path / "link", LIMIT)


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="sin FIFO en esta plataforma")
def test_a_fifo_does_not_block(tmp_path: Path) -> None:
    os.mkfifo(tmp_path / "fifo")

    def timed_out(*_args: object) -> None:
        raise TimeoutError("el lector se quedo bloqueado en la FIFO")

    previous = signal.signal(signal.SIGALRM, timed_out)
    signal.alarm(5)
    try:
        with pytest.raises(NotARegularFileError):
            read_regular_file_capped(tmp_path / "fifo", LIMIT)
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, previous)


def test_a_name_swapped_after_the_lstat_is_caught_by_the_fstat(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # El `lstat` ve un fichero corriente y el `fstat` del descriptor abierto ve otra cosa: la carrera que cierra el `fstat`.
    (tmp_path / "f").write_bytes(b"x")
    monkeypatch.setattr(safe_read.os, "fstat", lambda _descriptor: os.stat_result((stat.S_IFIFO | 0o600,) + (0,) * 9))
    with pytest.raises(NotARegularFileError):
        read_regular_file_capped(tmp_path / "f", LIMIT)


def test_the_file_is_opened_without_following_links_or_blocking(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "f").write_bytes(b"x")
    real_open = os.open
    seen_flags: list[int] = []

    def spy(path: object, flags: int, *args: object, **kwargs: object) -> int:
        seen_flags.append(flags)
        return real_open(path, flags, *args, **kwargs)

    monkeypatch.setattr(safe_read.os, "open", spy)
    read_regular_file_capped(tmp_path / "f", LIMIT)

    assert len(seen_flags) == 1
    for name in ("O_NOFOLLOW", "O_NONBLOCK"):
        if hasattr(os, name):
            assert seen_flags[0] & getattr(os, name)


def test_the_descriptor_is_closed_when_fdopen_fails(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "f").write_bytes(b"x")
    real_open = os.open
    descriptors: list[int] = []

    def spy(path: object, *args: object, **kwargs: object) -> int:
        descriptor = real_open(path, *args, **kwargs)
        descriptors.append(descriptor)
        return descriptor

    def refuse_fdopen(*_args: object, **_kwargs: object) -> None:
        raise IsADirectoryError("ahora es un directorio")

    monkeypatch.setattr(safe_read.os, "open", spy)
    monkeypatch.setattr(safe_read.os, "fdopen", refuse_fdopen)

    with pytest.raises(IsADirectoryError):
        read_regular_file_capped(tmp_path / "f", LIMIT)

    assert len(descriptors) == 1
    with pytest.raises(OSError):
        os.fstat(descriptors[0])  # cerrado: si sigue abierto, el descriptor se filtro


def test_the_guard_does_not_mask_the_original_error_when_fdopen_already_closed_the_descriptor(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "f").write_bytes(b"x")
    real_open = os.open
    descriptors: list[int] = []

    def spy(path: object, *args: object, **kwargs: object) -> int:
        descriptor = real_open(path, *args, **kwargs)
        descriptors.append(descriptor)
        return descriptor

    def close_then_fail(descriptor: int, *_args: object, **_kwargs: object) -> None:
        os.close(descriptor)  # lo que hace `io.open` si falla despues de crear el objeto crudo
        raise MemoryError("original")

    monkeypatch.setattr(safe_read.os, "open", spy)
    monkeypatch.setattr(safe_read.os, "fdopen", close_then_fail)

    with pytest.raises(MemoryError, match="original"):
        read_regular_file_capped(tmp_path / "f", LIMIT)

    assert len(descriptors) == 1


def test_an_io_error_other_than_not_found_propagates(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(path: object, *args: object, **kwargs: object) -> None:
        raise PermissionError(13, "denegado")

    monkeypatch.setattr(safe_read.os, "lstat", refuse)
    with pytest.raises(PermissionError):
        read_regular_file_capped(tmp_path / "f", LIMIT)


def test_presence_has_three_values(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert path_presence(tmp_path / "f") is False
    (tmp_path / "f").write_bytes(b"x")
    assert path_presence(tmp_path / "f") is True

    def refuse(path: object, *args: object, **kwargs: object) -> None:
        raise PermissionError(13, "denegado")

    monkeypatch.setattr(safe_read.os, "lstat", refuse)
    assert path_presence(tmp_path / "f") is None


def test_a_dangling_symlink_counts_as_present(tmp_path: Path) -> None:
    try:
        (tmp_path / "link").symlink_to(tmp_path / "no-existe")
    except (OSError, NotImplementedError):
        pytest.skip("este sistema no crea enlaces simbolicos")
    assert path_presence(tmp_path / "link") is True
