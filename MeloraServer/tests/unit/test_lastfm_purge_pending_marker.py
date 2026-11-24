"""Marca de agua `lastfm-last-purge` y marcador `lastfm-purge-pending`."""

from __future__ import annotations

import logging
import os
import re
import stat
import uuid
from datetime import UTC, datetime, timedelta, timezone

import pytest

from pathlib import Path

from melora.lastfm import purge_pending_marker as module
from melora.lastfm.purge_pending_marker import (
    LAST_PURGE_WATERMARK_NAME,
    PURGE_COMMAND,
    PURGE_PENDING_MARKER_NAME,
    MarkerOnDisk,
    UnreadableWatermarkError,
    clear_purge_pending_marker,
    read_last_purge_watermark,
    write_last_purge_watermark,
    write_purge_pending_marker,
    write_purge_undetermined_marker,
)

_NOW = datetime(2026, 11, 23, 10, 0, tzinfo=UTC)
_BACKUP = datetime(2026, 11, 1, 3, 0, tzinfo=UTC)
_PURGE = datetime(2026, 11, 10, 8, 30, tzinfo=UTC)


def _write(directory, *, now=_NOW) -> MarkerOnDisk:
    return write_purge_pending_marker(directory, backup_taken_at=_BACKUP, last_purge_at=_PURGE, now=now)


def test_watermark_round_trip_returns_an_aware_utc_datetime(tmp_path) -> None:
    write_last_purge_watermark(tmp_path, _PURGE)

    read = read_last_purge_watermark(tmp_path)

    assert read == _PURGE
    assert read.tzinfo is not None and read.utcoffset() == timedelta(0)


def test_watermark_is_normalised_to_utc(tmp_path) -> None:
    write_last_purge_watermark(tmp_path, datetime(2026, 11, 10, 10, 30, tzinfo=timezone(timedelta(hours=2))))

    assert read_last_purge_watermark(tmp_path) == _PURGE


def test_watermark_overwrites_the_previous_one(tmp_path) -> None:
    write_last_purge_watermark(tmp_path, _PURGE)
    later = _PURGE + timedelta(days=5)

    write_last_purge_watermark(tmp_path, later)

    assert read_last_purge_watermark(tmp_path) == later
    assert [path.name for path in tmp_path.iterdir()] == [LAST_PURGE_WATERMARK_NAME]


def test_watermark_without_file_is_none(tmp_path) -> None:
    assert read_last_purge_watermark(tmp_path) is None


@pytest.mark.parametrize("content", [b"", b"no es una fecha\n", b"\xff\xfe\x00", b"2026-11-10T08:30:00\n"])
def test_unreadable_watermark_is_not_reported_as_never_purged(tmp_path, content) -> None:
    (tmp_path / LAST_PURGE_WATERMARK_NAME).write_bytes(content)

    with pytest.raises(UnreadableWatermarkError):
        read_last_purge_watermark(tmp_path)


def test_watermark_write_failures_propagate(tmp_path) -> None:
    with pytest.raises(OSError):
        write_last_purge_watermark(tmp_path / "no-existe", _PURGE)


def test_watermark_rejects_a_naive_datetime(tmp_path) -> None:
    with pytest.raises(ValueError):
        write_last_purge_watermark(tmp_path, datetime(2026, 11, 10, 8, 30))


def test_a_watermark_far_in_the_future_is_unreadable_and_not_a_purge_date(tmp_path) -> None:
    write_last_purge_watermark(tmp_path, datetime(2099, 1, 1, tzinfo=UTC))

    with pytest.raises(UnreadableWatermarkError):
        read_last_purge_watermark(tmp_path)


def test_a_watermark_slightly_ahead_of_the_clock_is_still_accepted(tmp_path) -> None:
    ahead = datetime.now(UTC) + module.WATERMARK_FUTURE_TOLERANCE / 2
    write_last_purge_watermark(tmp_path, ahead)

    assert read_last_purge_watermark(tmp_path) == ahead


def test_the_future_tolerance_is_minutes_not_a_day(tmp_path) -> None:
    assert module.WATERMARK_FUTURE_TOLERANCE <= timedelta(minutes=15)
    write_last_purge_watermark(tmp_path, datetime.now(UTC) + timedelta(hours=1))

    with pytest.raises(UnreadableWatermarkError):
        read_last_purge_watermark(tmp_path)


def test_watermark_is_private_and_leaves_no_temporary_file(tmp_path) -> None:
    write_last_purge_watermark(tmp_path, _PURGE)

    assert [path.name for path in tmp_path.iterdir()] == [LAST_PURGE_WATERMARK_NAME]
    if os.name != "nt":
        assert stat.S_IMODE((tmp_path / LAST_PURGE_WATERMARK_NAME).stat().st_mode) == 0o600


def test_writes_the_marker_with_what_the_operator_needs(tmp_path) -> None:
    assert _write(tmp_path) is MarkerOnDisk.WRITTEN

    content = (tmp_path / PURGE_PENDING_MARKER_NAME).read_text(encoding="utf-8")
    assert f"Ejecuta: {PURGE_COMMAND}\n" in content
    assert "--yes" not in content
    assert "2026-11-23T10:00:00+00:00" in content
    assert "2026-11-01T03:00:00+00:00" in content
    assert "2026-11-10T08:30:00+00:00" in content
    assert "cachés" in content
    assert "ya se volvieron a purgar" not in content


def test_the_marker_carries_no_user_data(tmp_path) -> None:
    _write(tmp_path)

    content = (tmp_path / PURGE_PENDING_MARKER_NAME).read_text(encoding="utf-8")
    assert not re.search(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", content)  # user_id
    assert not re.search(r"[0-9a-f]{32}", content)  # digest o seudonimo en hex
    assert str(uuid.UUID(int=0)) not in content


def test_the_marker_is_private_and_leaves_no_temporary_file(tmp_path) -> None:
    _write(tmp_path)

    assert [path.name for path in tmp_path.iterdir()] == [PURGE_PENDING_MARKER_NAME]
    if os.name != "nt":
        assert stat.S_IMODE((tmp_path / PURGE_PENDING_MARKER_NAME).stat().st_mode) == 0o600


def test_an_existing_marker_is_kept_with_its_first_detection_date(tmp_path) -> None:
    _write(tmp_path)

    assert _write(tmp_path, now=datetime(2027, 1, 1, tzinfo=UTC)) is MarkerOnDisk.ALREADY_PRESENT

    content = (tmp_path / PURGE_PENDING_MARKER_NAME).read_text(encoding="utf-8")
    assert "2026-11-23" in content and "2027" not in content


def test_a_dangling_symlink_is_not_silent_and_is_not_followed(tmp_path, caplog) -> None:
    marker = tmp_path / PURGE_PENDING_MARKER_NAME
    try:
        marker.symlink_to(tmp_path / "no-existe")
    except (OSError, NotImplementedError):
        pytest.skip("este sistema no permite crear enlaces simbolicos")

    with caplog.at_level(logging.ERROR, logger=module.logger.name):
        assert _write(tmp_path) is MarkerOnDisk.NOT_PERSISTED

    assert "dangling_symlink" in caplog.text
    assert not (tmp_path / "no-existe").exists()


def test_a_failing_filesystem_is_logged_and_does_not_raise(tmp_path, monkeypatch, caplog) -> None:
    real_open = os.open

    def refuse_marker(path, *args, **kwargs):
        if os.path.basename(path) == PURGE_PENDING_MARKER_NAME:
            raise PermissionError("sin permiso")
        return real_open(path, *args, **kwargs)

    monkeypatch.setattr(module.os, "open", refuse_marker)

    with caplog.at_level(logging.ERROR, logger=module.logger.name):
        assert _write(tmp_path) is MarkerOnDisk.NOT_PERSISTED

    assert "write_failed error=PermissionError" in caplog.text
    assert list(tmp_path.iterdir()) == []


def test_the_marker_does_not_depend_on_hard_links(tmp_path, monkeypatch) -> None:
    def no_hard_links(*args, **kwargs):
        raise PermissionError("sin enlaces duros")

    monkeypatch.setattr(module.os, "link", no_hard_links, raising=False)

    assert _write(tmp_path) is MarkerOnDisk.WRITTEN
    assert (tmp_path / PURGE_PENDING_MARKER_NAME).exists()


def test_the_undetermined_notice_does_not_order_the_destructive_command(tmp_path) -> None:
    written = write_purge_undetermined_marker(tmp_path, reason="motivo fijo", backup_taken_at=_BACKUP, now=_NOW)
    assert written is MarkerOnDisk.WRITTEN

    content = (tmp_path / PURGE_PENDING_MARKER_NAME).read_text(encoding="utf-8")
    assert "NO SE PUDO DETERMINAR" in content
    assert "motivo: motivo fijo" in content
    assert "2026-11-01T03:00:00+00:00" in content
    assert f"Ejecuta: {PURGE_COMMAND}" not in content
    assert "No lo borres a mano" not in content
    assert "--yes" not in content
    assert "Si concluyes que no hubo" in content


def test_the_undetermined_notice_tolerates_an_unreadable_backup_date_and_carries_no_user_data(tmp_path) -> None:
    write_purge_undetermined_marker(tmp_path, reason="x", backup_taken_at=None, now=_NOW)

    content = (tmp_path / PURGE_PENDING_MARKER_NAME).read_text(encoding="utf-8")
    assert "copia restaurada tomada: no se pudo leer" in content
    assert not re.search(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", content)


def test_the_undetermined_notice_does_not_overwrite_an_existing_marker(tmp_path) -> None:
    _write(tmp_path)

    assert write_purge_undetermined_marker(tmp_path, reason="x", backup_taken_at=_BACKUP) is MarkerOnDisk.ALREADY_PRESENT

    assert f"Ejecuta: {PURGE_COMMAND}" in (tmp_path / PURGE_PENDING_MARKER_NAME).read_text(encoding="utf-8")


def test_the_confirmed_notice_replaces_an_undetermined_one(tmp_path, caplog) -> None:
    write_purge_undetermined_marker(tmp_path, reason="x", backup_taken_at=None, now=_NOW)

    with caplog.at_level(logging.WARNING, logger=module.logger.name):
        assert _write(tmp_path, now=datetime(2027, 1, 1, tzinfo=UTC)) is MarkerOnDisk.WRITTEN

    content = (tmp_path / PURGE_PENDING_MARKER_NAME).read_text(encoding="utf-8")
    assert f"Ejecuta: {PURGE_COMMAND}" in content and "NO SE PUDO DETERMINAR" not in content
    assert "2027-01-01" in content
    assert "replaced" in caplog.text
    assert [path.name for path in tmp_path.iterdir()] == [PURGE_PENDING_MARKER_NAME]
    assert stat.S_IMODE((tmp_path / PURGE_PENDING_MARKER_NAME).stat().st_mode) == 0o600 or os.name == "nt"


def test_an_undetermined_notice_replaces_an_earlier_undetermined_one_so_it_describes_the_current_restore(
    tmp_path,
) -> None:
    write_purge_undetermined_marker(tmp_path, reason="primero", backup_taken_at=_BACKUP, now=_NOW)
    later_backup = datetime(2026, 11, 5, tzinfo=UTC)

    assert write_purge_undetermined_marker(tmp_path, reason="segundo", backup_taken_at=later_backup) is MarkerOnDisk.WRITTEN

    content = (tmp_path / PURGE_PENDING_MARKER_NAME).read_text(encoding="utf-8")
    assert "motivo: segundo" in content and "primero" not in content
    assert "2026-11-05T00:00:00+00:00" in content


def test_a_confirmed_notice_is_never_replaced_by_an_undetermined_one_and_the_suppression_is_logged(
    tmp_path, caplog
) -> None:
    _write(tmp_path)

    with caplog.at_level(logging.WARNING, logger=module.logger.name):
        assert write_purge_undetermined_marker(tmp_path, reason="x", backup_taken_at=_BACKUP) is MarkerOnDisk.ALREADY_PRESENT

    assert f"Ejecuta: {PURGE_COMMAND}" in (tmp_path / PURGE_PENDING_MARKER_NAME).read_text(encoding="utf-8")
    assert "suppressed kind=no-determinado existing=confirmado" in caplog.text


def test_the_undetermined_orientation_matches_the_branch_and_qualifies_the_watermark_content(tmp_path) -> None:
    write_purge_undetermined_marker(tmp_path, reason="x", backup_taken_at=None, now=_NOW)
    unreadable_backup = (tmp_path / PURGE_PENDING_MARKER_NAME).read_text(encoding="utf-8")
    (tmp_path / PURGE_PENDING_MARKER_NAME).unlink()
    write_purge_undetermined_marker(tmp_path, reason="x", backup_taken_at=_BACKUP, now=_NOW)
    known_backup = (tmp_path / PURGE_PENDING_MARKER_NAME).read_text(encoding="utf-8")

    assert "no hay con que comparar" in unreadable_backup
    assert "no hay con que comparar" not in known_backup
    for content in (unreadable_backup, known_backup):
        assert "legible, plausible y posterior a la copia" in content
        assert content.count(PURGE_COMMAND) == 1
        assert "TODOS los usuarios" in content


def test_a_marker_of_unknown_kind_is_never_replaced(tmp_path) -> None:
    (tmp_path / PURGE_PENDING_MARKER_NAME).write_text("aviso ajeno", encoding="utf-8")

    assert _write(tmp_path) is MarkerOnDisk.NOT_PERSISTED

    assert (tmp_path / PURGE_PENDING_MARKER_NAME).read_text(encoding="utf-8") == "aviso ajeno"


@pytest.mark.parametrize(
    ("seed", "expected_log"),
    [
        (b"tipo-de-aviso: inventado\n", "existing=unrecognised-kind"),
        (b"sin linea de tipo\n", "existing=no-kind-line"),
    ],
)
def test_a_foreign_file_with_the_marker_name_is_not_a_notice_for_either_writer(tmp_path, caplog, seed, expected_log) -> None:
    marker = tmp_path / PURGE_PENDING_MARKER_NAME

    for write in (
        lambda: _write(tmp_path),
        lambda: write_purge_undetermined_marker(tmp_path, reason="x", backup_taken_at=_BACKUP),
    ):
        marker.write_bytes(seed)
        with caplog.at_level(logging.WARNING, logger=module.logger.name):
            assert write() is MarkerOnDisk.NOT_PERSISTED
        assert marker.read_bytes() == seed
    assert expected_log in caplog.text


def test_a_directory_with_the_marker_name_is_not_a_notice(tmp_path) -> None:
    (tmp_path / PURGE_PENDING_MARKER_NAME).mkdir()

    assert _write(tmp_path) is MarkerOnDisk.NOT_PERSISTED
    assert write_purge_undetermined_marker(tmp_path, reason="x", backup_taken_at=_BACKUP) is MarkerOnDisk.NOT_PERSISTED


def test_the_three_states_are_distinct_and_none_is_falsy() -> None:
    # Un `if resultado:` seria siempre verdadero: los llamadores deben comparar con un miembro.
    assert len(set(MarkerOnDisk)) == 3
    assert all(bool(state) for state in MarkerOnDisk)


def test_a_failing_filesystem_does_not_raise_when_writing_the_undetermined_notice(tmp_path, monkeypatch) -> None:
    def refuse(path, *args, **kwargs):
        raise PermissionError("sin permiso")

    monkeypatch.setattr(module.os, "open", refuse)

    assert (
        write_purge_undetermined_marker(tmp_path, reason="x", backup_taken_at=_BACKUP) is MarkerOnDisk.NOT_PERSISTED
    )


def test_a_failing_replace_returns_not_written_keeps_the_previous_marker_and_does_not_raise(
    tmp_path, monkeypatch, caplog
) -> None:
    write_purge_undetermined_marker(tmp_path, reason="primero", backup_taken_at=_BACKUP, now=_NOW)
    before = (tmp_path / PURGE_PENDING_MARKER_NAME).read_bytes()

    def refuse_replace(*args, **kwargs):
        raise PermissionError("bloqueado")

    monkeypatch.setattr(module.os, "replace", refuse_replace)

    with caplog.at_level(logging.ERROR, logger=module.logger.name):
        assert _write(tmp_path) is MarkerOnDisk.NOT_PERSISTED

    assert (tmp_path / PURGE_PENDING_MARKER_NAME).read_bytes() == before
    assert "write_failed error=PermissionError" in caplog.text
    assert [path.name for path in tmp_path.iterdir()] == [PURGE_PENDING_MARKER_NAME]


def test_a_failing_temporary_cleanup_does_not_propagate_even_when_replace_failed_too(
    tmp_path, monkeypatch, caplog
) -> None:
    # En Windows un solo bloqueo sobre el temporal rompe `replace` y `unlink` a la vez.
    write_purge_undetermined_marker(tmp_path, reason="primero", backup_taken_at=_BACKUP, now=_NOW)
    before = (tmp_path / PURGE_PENDING_MARKER_NAME).read_bytes()
    real_unlink = module.Path.unlink

    def refuse_replace(*args, **kwargs):
        raise PermissionError("bloqueado")

    def refuse_temporary_unlink(self, *args, **kwargs):
        if self.name.endswith(".tmp"):
            raise PermissionError("bloqueado")
        return real_unlink(self, *args, **kwargs)

    monkeypatch.setattr(module.os, "replace", refuse_replace)
    monkeypatch.setattr(module.Path, "unlink", refuse_temporary_unlink)

    with caplog.at_level(logging.ERROR, logger=module.logger.name):
        assert _write(tmp_path) is MarkerOnDisk.NOT_PERSISTED

    assert (tmp_path / PURGE_PENDING_MARKER_NAME).read_bytes() == before
    assert "temporary_cleanup_failed error=PermissionError" in caplog.text


@pytest.mark.parametrize(
    ("content", "expected"),
    [
        (b"aviso ajeno\n", "no-kind-line"),
        (b"tipo-de-aviso: inventado\n", "unrecognised-kind"),
    ],
)
def test_the_suppression_log_tells_unreadable_from_no_kind_line(tmp_path, caplog, content, expected) -> None:
    (tmp_path / PURGE_PENDING_MARKER_NAME).write_bytes(content)

    with caplog.at_level(logging.WARNING, logger=module.logger.name):
        assert _write(tmp_path) is MarkerOnDisk.NOT_PERSISTED

    assert f"existing={expected}" in caplog.text


def test_the_suppression_log_says_unreadable_for_an_io_error_reading_the_kind(tmp_path, monkeypatch, caplog) -> None:
    (tmp_path / PURGE_PENDING_MARKER_NAME).write_text("tipo-de-aviso: confirmado\n", encoding="utf-8")
    real_open = os.open

    def refuse_marker_read(path, *args, **kwargs):
        if Path(path).name == PURGE_PENDING_MARKER_NAME:
            raise PermissionError("bloqueado")
        return real_open(path, *args, **kwargs)

    monkeypatch.setattr(module.os, "open", refuse_marker_read)

    with caplog.at_level(logging.WARNING, logger=module.logger.name):
        assert _write(tmp_path) is MarkerOnDisk.NOT_PERSISTED

    assert "existing=unreadable" in caplog.text


def test_clearing_logs_what_it_deletes_and_deletes_even_a_marker_of_unknown_kind(tmp_path, caplog) -> None:
    (tmp_path / PURGE_PENDING_MARKER_NAME).write_text("formato anterior\n", encoding="utf-8")

    with caplog.at_level(logging.WARNING, logger=module.logger.name):
        clear_purge_pending_marker(tmp_path)

    assert "clearing existing=no-kind-line" in caplog.text
    assert not (tmp_path / PURGE_PENDING_MARKER_NAME).exists()


def test_clearing_an_absent_marker_logs_nothing(tmp_path, caplog) -> None:
    with caplog.at_level(logging.WARNING, logger=module.logger.name):
        clear_purge_pending_marker(tmp_path)

    assert caplog.text == ""


@pytest.mark.parametrize(
    "content",
    [
        b"0001-01-01T00:00:00+05:00\n",  # el extremo inferior: `astimezone` desborda y no es ValueError
        b"9999-12-31T23:59:59-05:00\n",  # el superior: tambien desborda al convertir
    ],
)
def test_a_watermark_out_of_range_is_unreadable_and_does_not_overflow(tmp_path, content) -> None:
    (tmp_path / LAST_PURGE_WATERMARK_NAME).write_bytes(content)

    with pytest.raises(UnreadableWatermarkError):
        read_last_purge_watermark(tmp_path)


def test_a_watermark_directory_is_unreadable(tmp_path) -> None:
    (tmp_path / LAST_PURGE_WATERMARK_NAME).mkdir()

    with pytest.raises(UnreadableWatermarkError):
        read_last_purge_watermark(tmp_path)


def test_a_watermark_symlink_is_unreadable_and_not_followed(tmp_path) -> None:
    target = tmp_path / "otro"
    target.write_text(_PURGE.isoformat(), encoding="utf-8")
    try:
        (tmp_path / LAST_PURGE_WATERMARK_NAME).symlink_to(target)
    except (OSError, NotImplementedError):
        pytest.skip("este sistema no crea enlaces simbolicos")

    with pytest.raises(UnreadableWatermarkError):
        read_last_purge_watermark(tmp_path)


def test_an_oversized_watermark_is_unreadable_and_is_not_read_whole(tmp_path) -> None:
    (tmp_path / LAST_PURGE_WATERMARK_NAME).write_bytes(b"2" * (module._WATERMARK_READ_LIMIT + 1))

    with pytest.raises(UnreadableWatermarkError, match="demasiado grande"):
        read_last_purge_watermark(tmp_path)


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="las FIFO solo existen en POSIX")
def test_a_fifo_watermark_is_unreadable_and_does_not_block(tmp_path) -> None:
    import signal

    os.mkfifo(tmp_path / LAST_PURGE_WATERMARK_NAME)

    def give_up(*_args) -> None:
        raise AssertionError("la lectura de la FIFO se ha bloqueado")

    previous = signal.signal(signal.SIGALRM, give_up)
    signal.alarm(5)  # si el codigo vuelve a ser vulnerable, esto da rojo en vez de colgar la bateria
    try:
        with pytest.raises(UnreadableWatermarkError):
            read_last_purge_watermark(tmp_path)
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, previous)


def test_an_lstat_that_raises_eacces_is_unreadable_not_a_crash(tmp_path, monkeypatch, caplog) -> None:
    # El tipo se lee por `os.lstat`/`os.open`, no por predicados de `pathlib`. Se SIMULA el EACCES: este Windows no
    # puede reproducir el PermissionError real. Con un marcador ya existente, para ejercitar la rama de sustitucion.
    assert (
        write_purge_undetermined_marker(tmp_path, reason="x", backup_taken_at=_BACKUP, now=_NOW)
        is MarkerOnDisk.WRITTEN
    )
    real_lstat = os.lstat

    def refuse(path, *args, **kwargs):
        if Path(path).name == PURGE_PENDING_MARKER_NAME:
            raise PermissionError(13, "denegado")
        return real_lstat(path, *args, **kwargs)

    monkeypatch.setattr(module.os, "lstat", refuse)

    with caplog.at_level(logging.WARNING, logger=module.logger.name):
        written = _write(tmp_path)
        clear_purge_pending_marker(tmp_path)

    assert written is MarkerOnDisk.NOT_PERSISTED
    assert "existing=unreadable" in caplog.text
    assert "not-a-regular-file" not in caplog.text


def test_marker_presence_only_treats_file_not_found_as_absent(tmp_path, monkeypatch) -> None:
    marker = tmp_path / PURGE_PENDING_MARKER_NAME
    assert module._marker_presence(marker) is False
    marker.write_text("x", encoding="utf-8")
    assert module._marker_presence(marker) is True

    def refuse(path, *args, **kwargs):
        raise PermissionError(13, "denegado")

    monkeypatch.setattr(module.os, "lstat", refuse)
    assert module._marker_presence(marker) is None


def test_a_marker_that_appears_between_the_check_and_the_creation_is_classified_not_unknown(
    tmp_path, monkeypatch, caplog
) -> None:
    # El marcador esta en disco, pero la comprobacion de ausencia dice que no hay nada: simula la carrera.
    _seed_confirmed_marker(tmp_path)
    monkeypatch.setattr(module, "_marker_presence", lambda path: False)

    with caplog.at_level(logging.WARNING, logger=module.logger.name):
        written = _write(tmp_path)

    assert written is MarkerOnDisk.ALREADY_PRESENT
    assert "existing=confirmado appeared_after_check=yes" in caplog.text
    assert "existing=unknown" not in caplog.text


def test_an_undeterminable_presence_over_an_existing_marker_is_suppressed_as_unreadable_and_keeps_it(
    tmp_path, monkeypatch, caplog
) -> None:
    # Sembrado en disco: con el directorio vacio este caso no ejercitaria nada.
    _seed_confirmed_marker(tmp_path)
    before = (tmp_path / PURGE_PENDING_MARKER_NAME).read_bytes()
    monkeypatch.setattr(module, "_marker_presence", lambda path: None)
    real_lstat = os.lstat

    def refuse(path, *args, **kwargs):
        if Path(path).name == PURGE_PENDING_MARKER_NAME:
            raise PermissionError(13, "denegado")
        return real_lstat(path, *args, **kwargs)

    monkeypatch.setattr(module.os, "lstat", refuse)

    with caplog.at_level(logging.WARNING, logger=module.logger.name):
        written = _write(tmp_path)

    assert written is MarkerOnDisk.NOT_PERSISTED
    assert "existing=unreadable" in caplog.text
    assert "existing=unknown" not in caplog.text
    assert (tmp_path / PURGE_PENDING_MARKER_NAME).read_bytes() == before


def _seed_confirmed_marker(directory) -> None:
    (directory / PURGE_PENDING_MARKER_NAME).write_text("tipo-de-aviso: confirmado\n", encoding="utf-8")


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="las FIFO solo existen en POSIX")
def test_a_fifo_marker_is_not_a_notice_and_does_not_block_write_or_clear(tmp_path) -> None:
    import signal

    os.mkfifo(tmp_path / PURGE_PENDING_MARKER_NAME)

    def give_up(*_args) -> None:
        raise AssertionError("la lectura del marcador se ha bloqueado")

    previous = signal.signal(signal.SIGALRM, give_up)
    signal.alarm(5)  # si el codigo vuelve a ser vulnerable, esto da rojo en vez de colgar la bateria
    try:
        assert _write(tmp_path) is MarkerOnDisk.NOT_PERSISTED
        clear_purge_pending_marker(tmp_path)
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, previous)


def test_a_marker_replaced_after_the_lstat_is_not_read_as_a_regular_file(tmp_path, monkeypatch, caplog) -> None:
    # Mitad anti-carrera: el `lstat` ve un fichero corriente y el `fstat` del descriptor ya abierto ve otra cosa
    # (el nombre se cambio entre medias). Sin la comprobacion con `fstat` se leeria como un confirmado valido.
    _seed_confirmed_marker(tmp_path)
    monkeypatch.setattr(module.os, "fstat", lambda _descriptor: os.stat_result((stat.S_IFIFO | 0o600,) + (0,) * 9))

    with caplog.at_level(logging.WARNING, logger=module.logger.name):
        assert _write(tmp_path) is MarkerOnDisk.NOT_PERSISTED

    assert "existing=not-a-regular-file" in caplog.text


def test_the_marker_is_opened_without_following_links_or_blocking(tmp_path, monkeypatch) -> None:
    _seed_confirmed_marker(tmp_path)
    real_open = os.open
    seen_flags = []

    def spy(path, flags, *args, **kwargs):
        if Path(path).name == PURGE_PENDING_MARKER_NAME and flags & os.O_WRONLY == 0:
            seen_flags.append(flags)
        return real_open(path, flags, *args, **kwargs)

    monkeypatch.setattr(module.os, "open", spy)

    assert _write(tmp_path) is MarkerOnDisk.ALREADY_PRESENT

    assert len(seen_flags) == 1
    for name in ("O_NOFOLLOW", "O_NONBLOCK"):
        if hasattr(os, name):
            assert seen_flags[0] & getattr(os, name)


def test_the_descriptor_is_closed_when_fdopen_fails_reading_the_marker(tmp_path, monkeypatch) -> None:
    _seed_confirmed_marker(tmp_path)
    real_open = os.open
    descriptors = []

    def spy(path, *args, **kwargs):
        descriptor = real_open(path, *args, **kwargs)
        if Path(path).name == PURGE_PENDING_MARKER_NAME:
            descriptors.append(descriptor)
        return descriptor

    def refuse_fdopen(*_args, **_kwargs):
        raise IsADirectoryError("ahora es un directorio")

    monkeypatch.setattr(module.os, "open", spy)
    monkeypatch.setattr(module.os, "fdopen", refuse_fdopen)

    with pytest.raises(IsADirectoryError):
        module._read_regular_file_capped(tmp_path / PURGE_PENDING_MARKER_NAME, 256)

    assert len(descriptors) == 1
    with pytest.raises(OSError):
        os.fstat(descriptors[0])  # cerrado: si sigue abierto, el descriptor se filtro


def test_a_dangling_symlink_check_that_raises_eacces_does_not_crash(tmp_path, monkeypatch) -> None:
    try:
        (tmp_path / PURGE_PENDING_MARKER_NAME).symlink_to(tmp_path / "no-existe")
    except (OSError, NotImplementedError):
        pytest.skip("este sistema no crea enlaces simbolicos")
    real = module.Path.exists

    def refuse(self, *args, **kwargs):
        if self.name == PURGE_PENDING_MARKER_NAME:
            raise PermissionError(13, "denegado")
        return real(self, *args, **kwargs)

    monkeypatch.setattr(module.Path, "exists", refuse)

    assert _write(tmp_path) is MarkerOnDisk.NOT_PERSISTED


def test_clearing_removes_the_marker_and_tolerates_its_absence(tmp_path) -> None:
    _write(tmp_path)

    clear_purge_pending_marker(tmp_path)
    clear_purge_pending_marker(tmp_path)

    assert not (tmp_path / PURGE_PENDING_MARKER_NAME).exists()
