"""Marca de agua `lastfm-last-purge` y marcador `lastfm-purge-pending`."""

from __future__ import annotations

import logging
import os
import re
import stat
import uuid
from datetime import UTC, datetime, timedelta, timezone

import pytest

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
    real_open = module.Path.open

    def refuse_marker_read(self, *args, **kwargs):
        if self.name == PURGE_PENDING_MARKER_NAME:
            raise PermissionError("bloqueado")
        return real_open(self, *args, **kwargs)

    monkeypatch.setattr(module.Path, "open", refuse_marker_read)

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


@pytest.mark.parametrize("predicate", ["is_symlink", "is_file", "exists"])
def test_a_pathlib_predicate_that_raises_eacces_is_unreadable_not_a_crash(tmp_path, monkeypatch, caplog, predicate) -> None:
    # En Python 3.12 (produccion) estos predicados relanzan EACCES; en 3.14 devuelven False. Aqui se SIMULA el 3.12
    # parcheando el predicado: este Windows no puede reproducir el PermissionError real.
    # Con un marcador ya existente, para ejercitar la rama de sustitucion y no solo la de creacion.
    assert (
        write_purge_undetermined_marker(tmp_path, reason="x", backup_taken_at=_BACKUP, now=_NOW)
        is MarkerOnDisk.WRITTEN
    )

    def refuse(self, *args, **kwargs):
        if self.name == PURGE_PENDING_MARKER_NAME:
            raise PermissionError(13, "denegado")
        return real(self, *args, **kwargs)

    real = getattr(module.Path, predicate)
    monkeypatch.setattr(module.Path, predicate, refuse)

    with caplog.at_level(logging.WARNING, logger=module.logger.name):
        written = _write(tmp_path)
        clear_purge_pending_marker(tmp_path)

    if predicate == "exists":
        # `exists` solo se consulta si es un enlace: aqui no lo es, asi que la escritura sustituye con normalidad.
        assert written is MarkerOnDisk.WRITTEN
    else:
        assert written is MarkerOnDisk.NOT_PERSISTED
        assert "existing=unreadable" in caplog.text
        assert "not-a-regular-file" not in caplog.text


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
