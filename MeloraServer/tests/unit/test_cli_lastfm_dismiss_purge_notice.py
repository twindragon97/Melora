"""`melora lastfm dismiss-purge-notice`: retira el aviso sin tocar datos y deja rastro (D-398)."""

from __future__ import annotations

import ast
import getpass
import inspect
import logging
import os
import textwrap
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
import sqlalchemy.ext.asyncio as sqlalchemy_asyncio

from melora.audit import store as audit_store
from melora.audit.entry import ActorKind, AuditAction, AuditOutcome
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
from melora.platform.errors import ConfigurationError

YES = SimpleNamespace(yes=True)
NO = SimpleNamespace(yes=False)
_NOW = datetime(2026, 11, 25, 10, 0, tzinfo=UTC)


@pytest.fixture
def instance_directory(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "security_journal_directory", lambda: tmp_path)

    monkeypatch.setattr(cli, "load_settings", lambda: SimpleNamespace(app_database_url="postgresql+asyncpg://x/y"))

    def database_down(*args, **kwargs):
        raise OSError("base caida")

    monkeypatch.setattr(sqlalchemy_asyncio, "create_async_engine", database_down)
    return tmp_path


class _FakeConnection:
    pass


class _FakeBegin:
    async def __aenter__(self) -> _FakeConnection:
        return _FakeConnection()

    async def __aexit__(self, *exc_info) -> None:
        return None


class _FakeEngine:
    def begin(self) -> _FakeBegin:
        return _FakeBegin()

    async def dispose(self) -> None:
        return None


@pytest.fixture
def audited_entries(instance_directory, monkeypatch) -> list:
    """Base disponible: `create_async_engine` da un motor falso y `record` apunta la entrada en una lista."""
    entries: list = []

    async def fake_record(connection, entry) -> None:
        entries.append(entry)

    monkeypatch.setattr(sqlalchemy_asyncio, "create_async_engine", lambda *a, **k: _FakeEngine())
    monkeypatch.setattr(audit_store, "record", fake_record)
    return entries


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


def test_with_the_database_available_it_writes_the_audit_row_and_the_file_line(
    audited_entries, instance_directory, capsys
) -> None:
    _seed_confirmed(instance_directory)

    exit_code = cli._lastfm_dismiss_purge_notice(YES)

    assert exit_code == 0
    assert [entry.action for entry in audited_entries] == [AuditAction.LASTFM_PURGE_NOTICE_DISMISSED]
    entry = audited_entries[0]
    assert entry.outcome is AuditOutcome.SUCCEEDED
    assert entry.actor.kind is ActorKind.SYSTEM
    assert len(_ledger_entries(instance_directory)) == 1
    captured = capsys.readouterr()
    assert "tabla de auditoría" in captured.out
    assert "NO ha quedado en la tabla de auditoría" not in captured.err


def test_with_the_database_down_the_dismissal_still_completes_and_says_so(
    instance_directory, capsys, caplog
) -> None:
    _seed_confirmed(instance_directory)

    with caplog.at_level(logging.ERROR, logger=cli.logger.name):
        exit_code = cli._lastfm_dismiss_purge_notice(YES)

    captured = capsys.readouterr()
    assert exit_code == 0
    assert not (instance_directory / PURGE_PENDING_MARKER_NAME).exists()
    assert len(_ledger_entries(instance_directory)) == 1
    assert "NO ha quedado en la tabla de auditoría" in captured.err
    assert "Aviso retirado" in captured.out
    assert any("audit_write_failed error=OSError" in record.getMessage() for record in caplog.records)
    assert "base caida" not in "".join(record.getMessage() for record in caplog.records)


def test_with_an_unusable_configuration_the_dismissal_still_completes(instance_directory, capsys, monkeypatch) -> None:
    _seed_confirmed(instance_directory)

    def broken_configuration():
        raise ConfigurationError("falta algo")

    monkeypatch.setattr(cli, "load_settings", broken_configuration)

    exit_code = cli._lastfm_dismiss_purge_notice(YES)

    assert exit_code == 0
    assert not (instance_directory / PURGE_PENDING_MARKER_NAME).exists()
    assert "NO ha quedado en la tabla de auditoría" in capsys.readouterr().err


def test_without_a_notice_nothing_is_audited(audited_entries, instance_directory) -> None:
    assert cli._lastfm_dismiss_purge_notice(YES) == 0

    assert audited_entries == []


def test_a_dismissal_refused_before_removal_is_not_audited(audited_entries, instance_directory) -> None:
    _seed_confirmed(instance_directory)
    (instance_directory / DISMISSALS_LEDGER_NAME).mkdir()

    assert cli._lastfm_dismiss_purge_notice(YES) == 1

    assert audited_entries == []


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


def test_a_trace_that_cannot_be_prepared_refuses_and_keeps_the_notice(instance_directory, capsys) -> None:
    _seed_confirmed(instance_directory)
    (instance_directory / DISMISSALS_LEDGER_NAME).mkdir()  # el nombre del rastro lo ocupa algo que no es un fichero

    exit_code = cli._lastfm_dismiss_purge_notice(YES)

    captured = capsys.readouterr()
    assert exit_code == 1
    assert (instance_directory / PURGE_PENDING_MARKER_NAME).exists()
    assert "NO se ha retirado" in captured.err
    assert "Aviso retirado" not in captured.out


def test_a_full_disk_when_preparing_the_trace_keeps_the_notice(instance_directory, capsys, monkeypatch) -> None:
    _seed_confirmed(instance_directory)
    real_open = os.open

    def refuse_temporary(path, *args, **kwargs):
        if str(path).endswith(".tmp"):
            raise OSError(28, "No space left on device")
        return real_open(path, *args, **kwargs)

    monkeypatch.setattr(module.os, "open", refuse_temporary)

    exit_code = cli._lastfm_dismiss_purge_notice(YES)

    assert exit_code == 1
    assert (instance_directory / PURGE_PENDING_MARKER_NAME).exists()
    assert "NO se ha retirado" in capsys.readouterr().err


def test_a_removal_without_trace_exits_non_zero_and_does_not_promise_a_server_log(
    instance_directory, capsys, monkeypatch
) -> None:
    _seed_confirmed(instance_directory)
    real_replace = os.replace

    def refuse_ledger(source, destination, *args, **kwargs):
        if Path(destination).name == DISMISSALS_LEDGER_NAME:
            raise OSError(5, "error de E/S")
        return real_replace(source, destination, *args, **kwargs)

    monkeypatch.setattr(module.os, "replace", refuse_ledger)

    exit_code = cli._lastfm_dismiss_purge_notice(YES)

    captured = capsys.readouterr()
    assert exit_code == 3
    assert not (instance_directory / PURGE_PENDING_MARKER_NAME).exists()
    assert "SIN RASTRO" in captured.err
    assert "registro del servidor" not in captured.err
    assert not any(path.name.endswith(".tmp") for path in instance_directory.iterdir())


def _refuse_ledger(monkeypatch) -> None:
    real_replace = os.replace

    def refuse(source, destination, *args, **kwargs):
        if Path(destination).name == DISMISSALS_LEDGER_NAME:
            raise OSError(5, "error de E/S")
        return real_replace(source, destination, *args, **kwargs)

    monkeypatch.setattr(module.os, "replace", refuse)


def test_no_file_and_no_row_prints_one_coherent_message_and_exits_3(instance_directory, capsys, monkeypatch) -> None:
    _seed_confirmed(instance_directory)
    _refuse_ledger(monkeypatch)

    exit_code = cli._lastfm_dismiss_purge_notice(YES)

    captured = capsys.readouterr()
    assert exit_code == 3
    assert captured.err.count("AVISO") == 1
    assert "SIN RASTRO" in captured.err
    assert "queda sólo en el directorio" not in captured.err
    assert "NO ha quedado en la tabla de auditoría" not in captured.err
    assert "Aviso retirado" not in captured.out


def test_no_file_but_a_row_exits_0_with_its_own_message(audited_entries, instance_directory, capsys, monkeypatch) -> None:
    _seed_confirmed(instance_directory)
    _refuse_ledger(monkeypatch)

    exit_code = cli._lastfm_dismiss_purge_notice(YES)

    captured = capsys.readouterr()
    assert exit_code == 0
    assert len(audited_entries) == 1
    assert captured.err.count("AVISO") == 1
    assert "sólo consta en la tabla de auditoría" in captured.err
    assert "SIN RASTRO" not in captured.err
    assert "queda sólo en el directorio" not in captured.err
    assert captured.out == ""


def test_a_file_and_a_row_exit_0_without_warnings(audited_entries, instance_directory, capsys) -> None:
    _seed_confirmed(instance_directory)

    exit_code = cli._lastfm_dismiss_purge_notice(YES)

    captured = capsys.readouterr()
    assert exit_code == 0
    assert captured.err == ""
    assert "Aviso retirado" in captured.out


def test_a_file_but_no_row_exits_0_and_says_the_trace_is_only_in_the_instance_directory(
    instance_directory, capsys
) -> None:
    _seed_confirmed(instance_directory)

    exit_code = cli._lastfm_dismiss_purge_notice(YES)

    captured = capsys.readouterr()
    assert exit_code == 0
    assert captured.err.count("AVISO") == 1
    assert "queda sólo en el directorio" in captured.err
    assert "SIN RASTRO" not in captured.err
    assert "Aviso retirado" in captured.out


def _fail_directory_sync(monkeypatch) -> None:
    def refuse(directory) -> None:
        raise OSError(5, "error de E/S")

    monkeypatch.setattr(module, "_fsync_directory", refuse)


def test_a_failed_directory_sync_still_reports_the_trace_as_written(tmp_path, monkeypatch, caplog) -> None:
    _seed_confirmed(tmp_path)
    _fail_directory_sync(monkeypatch)

    with caplog.at_level(logging.ERROR):
        outcome = dismiss_purge_pending_marker(tmp_path, now=_NOW)

    assert outcome is DismissOutcome.DISMISSED_TRACE_NOT_DURABLE
    ledger = (tmp_path / DISMISSALS_LEDGER_NAME).read_text(encoding="utf-8")
    assert f"{_NOW.isoformat()} retirado tipo=confirmado" in ledger
    assert "dismissal_trace_not_durable" in caplog.text
    assert not any(path.name.endswith(".tmp") for path in tmp_path.iterdir())


def test_the_command_says_the_trace_exists_but_may_not_be_durable(instance_directory, capsys, monkeypatch) -> None:
    _seed_confirmed(instance_directory)
    _fail_directory_sync(monkeypatch)

    exit_code = cli._lastfm_dismiss_purge_notice(YES)

    captured = capsys.readouterr()
    assert exit_code == 0
    assert "SIN RASTRO" not in captured.err
    assert "SÍ consta" in captured.err
    assert "retirado tipo=" in (instance_directory / DISMISSALS_LEDGER_NAME).read_text(encoding="utf-8")


def test_a_failed_replace_still_reports_no_trace_and_cleans_the_temporary(tmp_path, monkeypatch) -> None:
    _seed_confirmed(tmp_path)

    def refuse(source, destination, *args, **kwargs):
        raise OSError(5, "error de E/S")

    monkeypatch.setattr(module.os, "replace", refuse)

    outcome = dismiss_purge_pending_marker(tmp_path, now=_NOW)

    assert outcome is DismissOutcome.DISMISSED_WITHOUT_TRACE
    assert not (tmp_path / DISMISSALS_LEDGER_NAME).exists()
    assert not any(path.name.endswith(".tmp") for path in tmp_path.iterdir())


def test_a_failed_removal_writes_no_trace_and_leaves_no_temporary(instance_directory, monkeypatch) -> None:
    _seed_confirmed(instance_directory)
    marker = instance_directory / PURGE_PENDING_MARKER_NAME
    original_unlink = Path.unlink

    def refuse(self, *args, **kwargs):
        if self == marker:
            raise PermissionError("x")
        return original_unlink(self, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", refuse)

    cli._lastfm_dismiss_purge_notice(YES)

    assert [path.name for path in instance_directory.iterdir()] == [PURGE_PENDING_MARKER_NAME]


def test_the_subcommand_is_reachable_through_main_and_does_not_need_the_configuration(
    instance_directory, capsys, monkeypatch
) -> None:
    def broken_configuration():
        raise AssertionError("retirar el aviso no debe cargar la configuracion")

    monkeypatch.setattr(cli, "load_settings", broken_configuration)
    _seed_confirmed(instance_directory)

    exit_code = cli.main(["lastfm", "dismiss-purge-notice", "--yes"])

    assert exit_code == 0
    assert not (instance_directory / PURGE_PENDING_MARKER_NAME).exists()
    assert "Aviso retirado" in capsys.readouterr().out


def test_main_without_yes_only_explains(instance_directory, capsys, monkeypatch) -> None:
    monkeypatch.setattr(cli, "load_settings", lambda: (_ for _ in ()).throw(AssertionError("sin configuracion")))
    _seed_confirmed(instance_directory)

    assert cli.main(["lastfm", "dismiss-purge-notice"]) == 0

    assert (instance_directory / PURGE_PENDING_MARKER_NAME).exists()
    assert "NO borra ningun dato" in capsys.readouterr().out


def test_junk_and_overlong_lines_in_the_ledger_are_dropped_instead_of_blocking(tmp_path) -> None:
    ledger = tmp_path / DISMISSALS_LEDGER_NAME
    good = "2026-11-24T10:00:00+00:00 retirado tipo=confirmado"
    ledger.write_text(f"# comentario\n{good}\nbasura sin forma\n{'x' * 5000}\n", encoding="utf-8")
    _seed_confirmed(tmp_path)

    assert dismiss_purge_pending_marker(tmp_path, now=_NOW) is DismissOutcome.DISMISSED

    assert _ledger_entries(tmp_path) == [good, "2026-11-25T10:00:00+00:00 retirado tipo=confirmado"]


def _spy_on_ledger_descriptor(monkeypatch) -> tuple[list[int], list[int]]:
    """Devuelve (descriptores abiertos para el historial, descriptores cerrados con `os.close`)."""
    opened: list[int] = []
    closed: list[int] = []
    real_open = module.open_regular_file_descriptor
    real_close = os.close

    def spy_open(path):
        descriptor = real_open(path)
        opened.append(descriptor)
        return descriptor

    def spy_close(descriptor):
        closed.append(descriptor)
        real_close(descriptor)

    monkeypatch.setattr(module, "open_regular_file_descriptor", spy_open)
    monkeypatch.setattr(os, "close", spy_close)
    return opened, closed


def test_a_descriptor_is_closed_once_when_fdopen_raises(tmp_path, monkeypatch) -> None:
    ledger = tmp_path / DISMISSALS_LEDGER_NAME
    ledger.write_text("2026-11-24T10:00:00+00:00 retirado tipo=confirmado\n", encoding="utf-8")
    opened, closed = _spy_on_ledger_descriptor(monkeypatch)

    def failing_fdopen(*args, **kwargs):
        raise IsADirectoryError

    monkeypatch.setattr(os, "fdopen", failing_fdopen)

    with pytest.raises(IsADirectoryError):
        module._read_dismissal_entries(ledger)

    assert len(opened) == 1
    assert closed == opened
    with pytest.raises(OSError):
        os.fstat(opened[0])


def test_the_guard_does_not_mask_the_original_error_when_fdopen_already_closed_the_descriptor(
    tmp_path, monkeypatch
) -> None:
    ledger = tmp_path / DISMISSALS_LEDGER_NAME
    ledger.write_text("2026-11-24T10:00:00+00:00 retirado tipo=confirmado\n", encoding="utf-8")
    real_close = os.close

    def close_then_fail(descriptor, *args, **kwargs):
        real_close(descriptor)  # lo que hace `io.open` si falla despues de crear el objeto crudo
        raise MemoryError("original")

    monkeypatch.setattr(os, "fdopen", close_then_fail)

    with pytest.raises(MemoryError, match="original"):
        module._read_dismissal_entries(ledger)


def test_the_normal_read_does_not_close_the_descriptor_a_second_time(tmp_path, monkeypatch) -> None:
    ledger = tmp_path / DISMISSALS_LEDGER_NAME
    good = "2026-11-24T10:00:00+00:00 retirado tipo=confirmado"
    ledger.write_text(f"{good}\n", encoding="utf-8")
    opened, closed = _spy_on_ledger_descriptor(monkeypatch)

    assert module._read_dismissal_entries(ledger) == [good]

    assert len(opened) == 1
    assert closed == []  # lo cierra el manejador, no `os.close`
    with pytest.raises(OSError):
        os.fstat(opened[0])


def test_an_oversized_ledger_does_not_block_every_later_dismissal(tmp_path) -> None:
    ledger = tmp_path / DISMISSALS_LEDGER_NAME
    ledger.write_bytes(b"x" * (module._DISMISSALS_READ_LIMIT * 3))
    _seed_confirmed(tmp_path)

    assert dismiss_purge_pending_marker(tmp_path, now=_NOW) is DismissOutcome.DISMISSED

    assert _ledger_entries(tmp_path) == ["2026-11-25T10:00:00+00:00 retirado tipo=confirmado"]
    assert len((tmp_path / DISMISSALS_LEDGER_NAME).read_bytes()) < module._DISMISSALS_READ_LIMIT


def test_well_formed_lines_planted_in_front_do_not_push_the_real_history_out(tmp_path) -> None:
    ledger = tmp_path / DISMISSALS_LEDGER_NAME
    planted = "2026-01-01T00:00:00+00:00 retirado tipo=confirmado\n" * 400  # > 16 KiB
    assert len(planted) > module._DISMISSALS_READ_LIMIT
    real = [
        "2026-11-20T10:00:00+00:00 retirado tipo=confirmado",
        "2026-11-21T10:00:00+00:00 retirado tipo=no-determinado",
        "2026-11-22T10:00:00+00:00 retirado tipo=confirmado",
    ]
    ledger.write_text(planted + "\n".join(real) + "\n", encoding="utf-8")
    _seed_confirmed(tmp_path)

    assert dismiss_purge_pending_marker(tmp_path, now=_NOW) is DismissOutcome.DISMISSED

    entries = _ledger_entries(tmp_path)
    assert entries[-4:] == [*real, "2026-11-25T10:00:00+00:00 retirado tipo=confirmado"]


def test_a_line_whose_instant_is_not_a_date_is_dropped(tmp_path) -> None:
    ledger = tmp_path / DISMISSALS_LEDGER_NAME
    good = "2026-11-24T10:00:00+00:00 retirado tipo=confirmado"
    dashes = "-" * 19 + " retirado tipo=confirmado"
    no_zone = "2026-11-24T10:00:00 retirado tipo=confirmado"
    ledger.write_text(f"{dashes}\n{no_zone}\n{good}\n", encoding="utf-8")
    _seed_confirmed(tmp_path)

    dismiss_purge_pending_marker(tmp_path, now=_NOW)

    assert _ledger_entries(tmp_path) == [good, "2026-11-25T10:00:00+00:00 retirado tipo=confirmado"]


def _kinds_named_in_existing_marker_kind() -> set[str]:
    """Valores de los `_KIND_*` que el codigo fuente de `_existing_marker_kind` puede devolver (leido con `ast`)."""
    tree = ast.parse(textwrap.dedent(inspect.getsource(module._existing_marker_kind)))
    names = {node.id for node in ast.walk(tree) if isinstance(node, ast.Name) and node.id.startswith("_KIND_")}
    return {getattr(module, name) for name in names - {"_KIND_LINE_PREFIX"}}


def test_recordable_kinds_cover_everything_existing_marker_kind_can_return() -> None:
    returned = _kinds_named_in_existing_marker_kind()

    assert returned  # si el analisis no encuentra nada, la comprobacion no demuestra nada
    assert returned <= module._RECORDABLE_KINDS
    declared = {
        value
        for name, value in vars(module).items()
        if name.startswith("_KIND_") and name != "_KIND_LINE_PREFIX" and isinstance(value, str)
    }
    assert module._RECORDABLE_KINDS == declared


def test_a_line_with_an_invented_kind_is_dropped_and_every_real_kind_is_kept(tmp_path) -> None:
    ledger = tmp_path / DISMISSALS_LEDGER_NAME
    kept = [
        f"2026-11-24T10:0{index}:00+00:00 retirado tipo={kind}"
        for index, kind in enumerate(sorted(_kinds_named_in_existing_marker_kind()))
    ]
    ledger.write_text("2026-11-24T09:00:00+00:00 retirado tipo=inventado\n" + "\n".join(kept) + "\n", encoding="utf-8")
    _seed_confirmed(tmp_path)

    dismiss_purge_pending_marker(tmp_path, now=_NOW)

    assert _ledger_entries(tmp_path) == [*kept, "2026-11-25T10:00:00+00:00 retirado tipo=confirmado"]


def test_the_header_does_not_promise_more_than_the_file_can_prove(tmp_path) -> None:
    _seed_confirmed(tmp_path)
    dismiss_purge_pending_marker(tmp_path, now=_NOW)

    header = (tmp_path / DISMISSALS_LEDGER_NAME).read_text(encoding="utf-8")

    assert "acredita" not in header
    assert "editar o borrar lineas a mano" in header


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
    assert "No borres este fichero a mano" in content
    assert "no queda ningun rastro" in content
    assert "--yes" not in content
