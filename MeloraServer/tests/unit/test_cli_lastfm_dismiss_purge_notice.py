"""`melora lastfm dismiss-purge-notice`: retira el aviso sin tocar datos y deja rastro (D-398)."""

from __future__ import annotations

import getpass
import logging
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
import sqlalchemy.ext.asyncio as sqlalchemy_asyncio

from melora.entrypoints import cli
from melora.lastfm import purge_pending_marker as module
from melora.lastfm.purge_pending_marker import (
    DISMISS_COMMAND,
    DISMISSALS_LEDGER_NAME,
    LAST_PURGE_WATERMARK_NAME,
    PURGE_COMMAND,
    PURGE_PENDING_MARKER_NAME,
    DismissOutcome,
    NoticeNotRemovableError,
    dismiss_purge_pending_marker,
    write_purge_pending_marker,
    write_purge_undetermined_marker,
)
from melora.platform import config

YES = SimpleNamespace(yes=True)
NO = SimpleNamespace(yes=False)
_NOW = datetime(2026, 11, 25, 10, 0, tzinfo=UTC)


@pytest.fixture
def instance_directory(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "security_journal_directory", lambda: tmp_path)

    def no_database(*args, **kwargs):
        raise AssertionError("retirar el aviso no debe abrir la base")

    monkeypatch.setattr(sqlalchemy_asyncio, "create_async_engine", no_database)
    return tmp_path


def _seed_confirmed(directory: Path) -> None:
    write_purge_pending_marker(directory, backup_taken_at=_NOW, last_purge_at=_NOW, now=_NOW)


def test_with_a_notice_it_is_removed_and_leaves_a_trace(instance_directory, capsys, caplog) -> None:
    _seed_confirmed(instance_directory)

    with caplog.at_level(logging.WARNING, logger=module.logger.name):
        exit_code = cli._lastfm_dismiss_purge_notice(YES)

    assert exit_code == 0
    assert not (instance_directory / PURGE_PENDING_MARKER_NAME).exists()
    traces = [record.getMessage() for record in caplog.records if "dismissed_by_operator" in record.getMessage()]
    assert len(traces) == 1
    assert "at=" in traces[0]
    assert "os_user=" in traces[0]
    assert "existing=confirmado" in traces[0]
    assert "Aviso retirado" in capsys.readouterr().out


def test_the_trace_names_the_kind_of_an_undetermined_notice(tmp_path, caplog) -> None:
    write_purge_undetermined_marker(tmp_path, reason="motivo fijo", backup_taken_at=None, now=_NOW)

    with caplog.at_level(logging.WARNING, logger=module.logger.name):
        outcome = dismiss_purge_pending_marker(tmp_path, now=_NOW)

    assert outcome is DismissOutcome.DISMISSED
    assert any("existing=no-determinado" in record.getMessage() for record in caplog.records)
    assert any("2026-11-25T10:00:00+00:00" in record.getMessage() for record in caplog.records)


def test_the_command_says_it_does_not_fulfil_the_obligation_when_removing(instance_directory, capsys) -> None:
    _seed_confirmed(instance_directory)

    cli._lastfm_dismiss_purge_notice(YES)

    out = capsys.readouterr().out
    assert "NO se ha cumplido" in out
    assert "no se ha borrado ningún dato" in out.lower()


def test_without_yes_it_only_explains_and_removes_nothing(instance_directory, capsys) -> None:
    _seed_confirmed(instance_directory)

    exit_code = cli._lastfm_dismiss_purge_notice(NO)

    out = capsys.readouterr().out
    assert exit_code == 0
    assert (instance_directory / PURGE_PENDING_MARKER_NAME).exists()
    assert "NO borra ningun dato" in out
    assert "ni cumple la obligacion" in out
    assert PURGE_COMMAND in out


def test_without_a_notice_it_is_not_an_error_and_does_not_claim_to_have_removed(
    instance_directory, capsys, caplog
) -> None:
    with caplog.at_level(logging.WARNING, logger=module.logger.name):
        exit_code = cli._lastfm_dismiss_purge_notice(YES)

    out = capsys.readouterr().out
    assert exit_code == 0
    assert "No hay ningún aviso" in out
    assert "Aviso retirado" not in out
    assert not any("dismissed_by_operator" in record.getMessage() for record in caplog.records)


def test_a_notice_that_cannot_be_deleted_fails_and_does_not_report_success(
    instance_directory, capsys, monkeypatch, caplog
) -> None:
    _seed_confirmed(instance_directory)
    marker = instance_directory / PURGE_PENDING_MARKER_NAME
    original_unlink = Path.unlink

    def refuse(self, *args, **kwargs):
        if self == marker:
            raise PermissionError("solo lectura")
        return original_unlink(self, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", refuse)

    with caplog.at_level(logging.WARNING, logger=module.logger.name):
        exit_code = cli._lastfm_dismiss_purge_notice(YES)

    captured = capsys.readouterr()
    assert exit_code == 1
    assert marker.exists()
    assert "NO se ha retirado" in captured.err
    assert "Aviso retirado" not in captured.out
    assert not any("dismissed_by_operator" in record.getMessage() for record in caplog.records)


def test_when_presence_cannot_be_determined_it_fails_instead_of_assuming_absence(
    instance_directory, capsys, monkeypatch
) -> None:
    _seed_confirmed(instance_directory)
    monkeypatch.setattr(module, "path_presence", lambda path: None)

    exit_code = cli._lastfm_dismiss_purge_notice(YES)

    captured = capsys.readouterr()
    assert exit_code == 1
    assert (instance_directory / PURGE_PENDING_MARKER_NAME).exists()
    assert "No hay ningún aviso" not in captured.out


def test_the_function_raises_when_the_notice_cannot_be_removed(tmp_path, monkeypatch) -> None:
    _seed_confirmed(tmp_path)
    monkeypatch.setattr(Path, "unlink", lambda self, *a, **k: (_ for _ in ()).throw(PermissionError("x")))

    with pytest.raises(NoticeNotRemovableError):
        dismiss_purge_pending_marker(tmp_path)


def test_no_provider_data_is_touched(instance_directory) -> None:
    _seed_confirmed(instance_directory)
    watermark = instance_directory / LAST_PURGE_WATERMARK_NAME
    watermark.write_text("2026-11-10T08:30:00+00:00\n", encoding="utf-8")
    journal = instance_directory / "otro-fichero"
    journal.write_text("intacto", encoding="utf-8")

    cli._lastfm_dismiss_purge_notice(YES)

    assert sorted(path.name for path in instance_directory.iterdir()) == sorted(
        [LAST_PURGE_WATERMARK_NAME, "otro-fichero", DISMISSALS_LEDGER_NAME]
    )
    assert watermark.read_text(encoding="utf-8") == "2026-11-10T08:30:00+00:00\n"
    assert journal.read_text(encoding="utf-8") == "intacto"


def _ledger_entries(directory: Path) -> list[str]:
    text = (directory / DISMISSALS_LEDGER_NAME).read_text(encoding="utf-8")
    return [line for line in text.splitlines() if line and not line.startswith("#")]


def test_dismissal_leaves_a_durable_trace_with_instant_and_kind(tmp_path) -> None:
    write_purge_undetermined_marker(tmp_path, reason="motivo fijo", backup_taken_at=None, now=_NOW)

    outcome = dismiss_purge_pending_marker(tmp_path, now=_NOW)

    assert outcome is DismissOutcome.DISMISSED
    assert _ledger_entries(tmp_path) == ["2026-11-25T10:00:00+00:00 retirado tipo=no-determinado"]
    text = (tmp_path / DISMISSALS_LEDGER_NAME).read_text(encoding="utf-8")
    assert "no se guarda ningun usuario" in text
    assert getpass.getuser() not in "".join(_ledger_entries(tmp_path))


def test_two_dismissals_accumulate_in_order(tmp_path) -> None:
    write_purge_undetermined_marker(tmp_path, reason="motivo fijo", backup_taken_at=None, now=_NOW)
    dismiss_purge_pending_marker(tmp_path, now=_NOW)
    _seed_confirmed(tmp_path)
    dismiss_purge_pending_marker(tmp_path, now=_NOW + timedelta(hours=1))

    assert _ledger_entries(tmp_path) == [
        "2026-11-25T10:00:00+00:00 retirado tipo=no-determinado",
        "2026-11-25T11:00:00+00:00 retirado tipo=confirmado",
    ]


def test_the_ledger_is_bounded_to_the_most_recent_entries(tmp_path) -> None:
    total = module._DISMISSALS_KEPT + 7
    for index in range(total):
        _seed_confirmed(tmp_path)
        dismiss_purge_pending_marker(tmp_path, now=_NOW + timedelta(minutes=index))

    entries = _ledger_entries(tmp_path)
    assert len(entries) == module._DISMISSALS_KEPT
    assert entries[-1].startswith((_NOW + timedelta(minutes=total - 1)).isoformat())
    assert entries[0].startswith((_NOW + timedelta(minutes=7)).isoformat())


@pytest.mark.skipif(os.name == "nt", reason="los modos POSIX no se aplican en NTFS")
def test_the_ledger_is_mode_0600(tmp_path) -> None:
    _seed_confirmed(tmp_path)
    dismiss_purge_pending_marker(tmp_path, now=_NOW)

    assert (tmp_path / DISMISSALS_LEDGER_NAME).stat().st_mode & 0o777 == 0o600


def test_a_trace_failure_still_removes_the_notice_and_says_so_out_loud(instance_directory, capsys) -> None:
    _seed_confirmed(instance_directory)
    (instance_directory / DISMISSALS_LEDGER_NAME).mkdir()  # el nombre del rastro lo ocupa algo que no es un fichero

    exit_code = cli._lastfm_dismiss_purge_notice(YES)

    captured = capsys.readouterr()
    assert exit_code == 0
    assert not (instance_directory / PURGE_PENDING_MARKER_NAME).exists()
    assert "NO se ha podido guardar" in captured.err
    assert "el rastro queda" not in captured.out


def test_a_failed_removal_writes_no_trace(instance_directory, monkeypatch) -> None:
    _seed_confirmed(instance_directory)
    monkeypatch.setattr(Path, "unlink", lambda self, *a, **k: (_ for _ in ()).throw(PermissionError("x")))

    cli._lastfm_dismiss_purge_notice(YES)

    assert not (instance_directory / DISMISSALS_LEDGER_NAME).exists()


def test_the_command_output_mentions_the_trace_without_an_absolute_path(instance_directory, capsys) -> None:
    _seed_confirmed(instance_directory)

    cli._lastfm_dismiss_purge_notice(YES)

    captured = capsys.readouterr()
    assert "historial de retiradas" in captured.out
    assert "no quién" in captured.out
    assert str(instance_directory) not in captured.out + captured.err
    assert DISMISSALS_LEDGER_NAME not in captured.out + captured.err


@pytest.mark.parametrize("kind", ["confirmed", "undetermined"])
def test_both_notices_name_the_command_that_removes_them(tmp_path, kind) -> None:
    if kind == "confirmed":
        _seed_confirmed(tmp_path)
    else:
        write_purge_undetermined_marker(tmp_path, reason="motivo fijo", backup_taken_at=_NOW, now=_NOW)

    content = (tmp_path / PURGE_PENDING_MARKER_NAME).read_text(encoding="utf-8")

    assert DISMISS_COMMAND in content
    assert "no cumple la obligacion" in content
    assert "--yes" not in content
