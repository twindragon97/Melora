"""`melora lastfm purge-data`: mensajes claros y codigo de salida distinto de 0 cuando algo no se hizo."""

from __future__ import annotations

import os
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from melora.backup.restore_plan import RESTORE_MARKER_NAME
from melora.entrypoints import cli
from melora.lastfm import instance_purge
from melora.lastfm.instance_purge import InstancePurgeCounts, PurgeWatermarkWriteError
from melora.platform import config
from melora.platform.security_journal.format import JournalFormatError

SETTINGS = SimpleNamespace(owner_database_url="postgresql+asyncpg://user:pw@localhost/none")
YES = SimpleNamespace(yes=True)
COUNTS = InstancePurgeCounts(*([0] * 16))


@pytest.fixture
def instance_directory(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "security_journal_directory", lambda: tmp_path)
    return tmp_path


def test_a_missing_subject_digest_prints_a_clear_message_and_fails(monkeypatch, capsys, instance_directory) -> None:
    async def failing_purge(engine):
        raise JournalFormatError("el sujeto no tiene subject_digest")

    monkeypatch.setattr(instance_purge, "purge_instance_lastfm_data", failing_purge)

    exit_code = cli._lastfm_purge_data(SETTINGS, YES)

    error = capsys.readouterr().err
    assert exit_code == 1
    assert "No se ha borrado nada" in error
    assert "subject_digest" in error
    assert "pw" not in error


def test_refuses_while_a_restore_is_pending_and_deletes_nothing(monkeypatch, capsys, instance_directory) -> None:
    (instance_directory / RESTORE_MARKER_NAME).write_text("pendiente", encoding="utf-8")
    called = []

    async def purge(engine):
        called.append(True)
        return COUNTS

    monkeypatch.setattr(instance_purge, "purge_instance_lastfm_data", purge)

    exit_code = cli._lastfm_purge_data(SETTINGS, YES)

    error = capsys.readouterr().err
    assert exit_code == 1
    assert called == []
    assert "restauración sin cerrar" in error
    assert (instance_directory / RESTORE_MARKER_NAME).exists()


def test_a_complete_purge_exits_zero(monkeypatch, capsys, instance_directory) -> None:
    async def purge(engine):
        return COUNTS

    monkeypatch.setattr(instance_purge, "purge_instance_lastfm_data", purge)

    assert cli._lastfm_purge_data(SETTINGS, YES) == 0
    assert capsys.readouterr().err == ""


def test_an_incomplete_journal_flush_warns_on_stderr_and_exits_nonzero(monkeypatch, capsys, instance_directory) -> None:
    async def purge(engine):
        return replace(COUNTS, journal_flushed=False)

    monkeypatch.setattr(instance_purge, "purge_instance_lastfm_data", purge)

    exit_code = cli._lastfm_purge_data(SETTINGS, YES)

    captured = capsys.readouterr()
    assert exit_code == 1
    assert "Borrado:" in captured.out
    assert "No restaures una copia anterior" in captured.err
    # El texto, no solo el codigo: afirma lo que sabe («no se pudo confirmar»), no que las lineas «no llegaron».
    assert "no se pudo confirmar que las líneas del diario de seguridad llegaran al fichero" in captured.err
    assert "no llegaron" not in captured.err


def test_a_watermark_write_failure_exits_nonzero_and_says_the_purge_was_done(
    monkeypatch, capsys, instance_directory
) -> None:
    async def purge(engine):
        raise PurgeWatermarkWriteError(COUNTS)

    monkeypatch.setattr(instance_purge, "purge_instance_lastfm_data", purge)

    exit_code = cli._lastfm_purge_data(SETTINGS, YES)

    error = capsys.readouterr().err
    assert exit_code == 1
    assert "SE HIZO" in error
    assert "idempotente" in error


def test_a_watermark_write_failure_also_prints_the_counts(monkeypatch, capsys, instance_directory) -> None:
    async def purge(engine):
        raise PurgeWatermarkWriteError(COUNTS)

    monkeypatch.setattr(instance_purge, "purge_instance_lastfm_data", purge)

    cli._lastfm_purge_data(SETTINGS, YES)

    assert "Borrado:" in capsys.readouterr().out


def test_an_undeterminable_restore_marker_blocks_the_purge_and_says_so(
    monkeypatch, capsys, instance_directory
) -> None:
    # El EACCES real no se reproduce en este Windows: se simula haciendo que `lstat` falle solo para el marcador.
    # En Linux (produccion) `os.path.lexists` pasaria por ese `lstat` y daria False: el purgado seguiria adelante.
    real_lstat = os.lstat

    def lstat_refusing_the_marker(path, *args, **kwargs):
        if Path(path).name == RESTORE_MARKER_NAME:
            raise PermissionError(13, "denegado")
        return real_lstat(path, *args, **kwargs)

    monkeypatch.setattr(os, "lstat", lstat_refusing_the_marker)
    called = []

    async def purge(engine):
        called.append(True)
        return COUNTS

    monkeypatch.setattr(instance_purge, "purge_instance_lastfm_data", purge)

    assert cli._lastfm_purge_data(SETTINGS, YES) == 1

    error = capsys.readouterr().err
    assert called == []
    assert "no se pudo comprobar" in error
    assert str(instance_directory) not in error


def test_a_dangling_restore_marker_symlink_still_blocks_the_purge(monkeypatch, capsys, instance_directory) -> None:
    link = instance_directory / RESTORE_MARKER_NAME
    try:
        link.symlink_to(instance_directory / "no-existe")
    except (OSError, NotImplementedError):
        pytest.skip("sin permiso para crear enlaces simbolicos")
    called = []

    async def purge(engine):
        called.append(True)
        return COUNTS

    monkeypatch.setattr(instance_purge, "purge_instance_lastfm_data", purge)

    assert cli._lastfm_purge_data(SETTINGS, YES) == 1
    assert called == []
