"""Los lectores del diario de seguridad abren sin seguir enlaces y solo ficheros corrientes (D-396, segunda mitad).

Lo que cubre FIFO y enlaces solo existe en POSIX: en Windows estas pruebas se saltan y NO prueban nada aqui. Las que
pueden colgarse llevan `signal.alarm(5)` para dar rojo en vez de bloquear la bateria si el codigo vuelve a ser vulnerable.
"""

from __future__ import annotations

import errno
import os
import signal
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest

from melora.platform import safe_read
from melora.platform.keyring import Keyring
from melora.platform.safe_read import NotARegularFileError, open_regular_file_descriptor
from melora.platform.security_journal.checkpoint import (
    CheckpointState,
    UnverifiableReason,
    read_checkpoint,
)
from melora.platform.security_journal.export import _copy_under_lock
from melora.platform.security_journal.reconcile import JournalReconciliationError, read_journal_fields
from melora.platform.security_journal.writer import (
    JournalCorrupt,
    read_journal_line_hashes,
    read_journal_tail,
)

posix_only = pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="sin FIFO en esta plataforma")


def _keyring() -> Keyring:
    return Keyring(active_version=1, keys_by_version={1: b"\x01" * 32})


@contextmanager
def _five_second_limit() -> Iterator[None]:
    def timed_out(*_args: object) -> None:
        raise TimeoutError("el lector se quedo bloqueado")

    previous = signal.signal(signal.SIGALRM, timed_out)
    signal.alarm(5)
    try:
        yield
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, previous)


def _symlink_to_real_file(tmp_path: Path) -> Path:
    (tmp_path / "real").write_bytes(b"x\n")
    link = tmp_path / "link"
    try:
        link.symlink_to(tmp_path / "real")
    except (OSError, NotImplementedError):
        pytest.skip("este sistema no crea enlaces simbolicos")
    return link


def test_descriptor_of_a_regular_file_is_readable_without_cap(tmp_path: Path) -> None:
    (tmp_path / "f").write_bytes(b"a" * 100_000)
    descriptor = open_regular_file_descriptor(tmp_path / "f")
    try:
        assert len(os.read(descriptor, 200_000)) == 100_000
    finally:
        os.close(descriptor)


def test_descriptor_of_a_missing_file_raises_file_not_found(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        open_regular_file_descriptor(tmp_path / "no-existe")


def test_descriptor_of_a_directory_is_refused(tmp_path: Path) -> None:
    with pytest.raises(NotARegularFileError):
        open_regular_file_descriptor(tmp_path)


def test_descriptor_is_closed_when_the_fstat_refuses_it(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # `safe_read.os` ES el modulo `os` global: parchearlo directamente tambien parchearia el `os.fstat` con el que
    # esta prueba comprueba el cierre, y el `PermissionError` (un `OSError`) satisfaria ese `raises` sin mirar nada.
    # Por eso el doble es un proxy que solo `safe_read` ve, y la comprobacion final usa el `os` real.
    (tmp_path / "f").write_bytes(b"x")
    descriptors: list[int] = []

    class _OsWhoseFstatFails:
        def __getattr__(self, name: str) -> object:
            return getattr(os, name)

        def open(self, path: object, *args: object, **kwargs: object) -> int:
            descriptors.append(os.open(path, *args, **kwargs))
            return descriptors[-1]

        def fstat(self, _descriptor: int) -> None:
            raise PermissionError(13, "denegado")

    monkeypatch.setattr(safe_read, "os", _OsWhoseFstatFails())
    with pytest.raises(PermissionError):
        open_regular_file_descriptor(tmp_path / "f")
    monkeypatch.undo()

    assert len(descriptors) == 1
    with pytest.raises(OSError) as closed:
        os.fstat(descriptors[0])
    assert closed.value.errno == errno.EBADF  # cerrado: si sigue abierto, el descriptor se filtro


@posix_only
def test_checkpoint_fifo_does_not_hang_and_is_unreadable(tmp_path: Path) -> None:
    os.mkfifo(tmp_path / "checkpoint")
    with _five_second_limit():
        reading = read_checkpoint(tmp_path / "checkpoint", _keyring(), "instancia")
    assert reading.state is CheckpointState.UNVERIFIABLE
    assert reading.reason is UnverifiableReason.UNREADABLE


def test_checkpoint_over_the_cap_is_unreadable_without_loading_it_whole(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "checkpoint").write_bytes(b" " * (1024 * 1024))

    def refuse(_self: Path) -> bytes:
        raise AssertionError("el punto de control no se carga entero con read_bytes")

    monkeypatch.setattr(Path, "read_bytes", refuse)
    reading = read_checkpoint(tmp_path / "checkpoint", _keyring(), "instancia")
    assert reading.state is CheckpointState.UNVERIFIABLE
    assert reading.reason is UnverifiableReason.UNREADABLE


def test_checkpoint_symlink_is_unreadable(tmp_path: Path) -> None:
    link = _symlink_to_real_file(tmp_path)
    reading = read_checkpoint(link, _keyring(), "instancia")
    assert reading.state is CheckpointState.UNVERIFIABLE
    assert reading.reason is UnverifiableReason.UNREADABLE


def test_journal_tail_refuses_a_symlink(tmp_path: Path) -> None:
    with pytest.raises(JournalCorrupt):
        read_journal_tail(_symlink_to_real_file(tmp_path))


def test_journal_line_hashes_refuse_a_symlink(tmp_path: Path) -> None:
    with pytest.raises(JournalCorrupt):
        read_journal_line_hashes(_symlink_to_real_file(tmp_path), 1, 1)


def test_reconcile_reader_refuses_a_symlink_as_a_closed_failure(tmp_path: Path) -> None:
    with pytest.raises(JournalReconciliationError):
        read_journal_fields(_symlink_to_real_file(tmp_path))


def test_export_copy_refuses_a_symlink_source(tmp_path: Path) -> None:
    link = _symlink_to_real_file(tmp_path)
    with pytest.raises(NotARegularFileError):
        _copy_under_lock(link, tmp_path / "destino")
    assert not (tmp_path / "destino").exists()


def test_journal_readers_open_through_the_hardened_opener(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Independiente de la plataforma: en Windows `O_NOFOLLOW` no existe y las pruebas de enlaces se saltan, asi que
    # esto es lo unico que ve aqui que un lector vuelva a abrir con `os.open` a pelo.
    from melora.platform.security_journal import export, reconcile, writer

    (tmp_path / "journal").write_bytes(b"")
    calls: list[str] = []

    def spy_writer(path: Path) -> int:
        calls.append("writer")
        raise JournalCorrupt("spy")

    def spy_reconcile(path: Path) -> int:
        calls.append("reconcile")
        raise JournalCorrupt("spy")

    def spy_export(path: Path) -> int:
        calls.append("export")
        raise NotARegularFileError

    monkeypatch.setattr(writer, "open_journal_for_read", spy_writer)
    monkeypatch.setattr(reconcile, "open_journal_for_read", spy_reconcile)
    monkeypatch.setattr(export, "open_regular_file_descriptor", spy_export)

    for call in (
        lambda: read_journal_tail(tmp_path / "journal"),
        lambda: read_journal_line_hashes(tmp_path / "journal", 1, 1),
        lambda: reconcile._read_journal_bytes(tmp_path / "journal"),
        lambda: _copy_under_lock(tmp_path / "journal", tmp_path / "destino"),
    ):
        with pytest.raises((JournalCorrupt, NotARegularFileError)):
            call()
    assert calls == ["writer", "writer", "reconcile", "export"]


@posix_only
def test_journal_readers_do_not_hang_on_a_fifo(tmp_path: Path) -> None:
    os.mkfifo(tmp_path / "fifo")
    with _five_second_limit():
        with pytest.raises(JournalCorrupt):
            read_journal_tail(tmp_path / "fifo")
        with pytest.raises(JournalCorrupt):
            read_journal_line_hashes(tmp_path / "fifo", 1, 1)
        with pytest.raises(JournalReconciliationError):
            read_journal_fields(tmp_path / "fifo")
        with pytest.raises(NotARegularFileError):
            _copy_under_lock(tmp_path / "fifo", tmp_path / "destino")
