"""Pruebas unitarias de la ejecucion de una restauracion (M25 P3-2). Sin base ni `pg_restore`: lanzador falso."""

from __future__ import annotations

import asyncio
import os
import stat
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from melora.backup import restore
from melora.backup.database_dump import _iso
from melora.backup.errors import BackupError
from melora.backup.restore import build_pg_restore_argv, restore_backup
from melora.backup.restore_plan import RESTORE_MARKER_NAME
from melora.lastfm.purge_pending_marker import (
    LAST_PURGE_WATERMARK_NAME,
    PURGE_COMMAND,
    PURGE_PENDING_MARKER_NAME,
    MarkerOnDisk,
)
from melora.platform.config import DatabaseRoleCredentials, Settings

OWNER_PASSWORD = "s3cr3t-owner-password"
POSIX_ONLY = pytest.mark.skipif(os.name == "nt", reason="los modos POSIX no existen en Windows")


def _settings(owner_password: str | None = OWNER_PASSWORD) -> Settings:
    unused = DatabaseRoleCredentials(user="unused", password=None)
    return Settings(
        db_host="db.internal",
        db_port=5432,
        db_name="melora_ci",
        db_owner=DatabaseRoleCredentials(user="melora_owner", password=owner_password),
        db_app=unused,
        db_worker=unused,
        api_host="127.0.0.1",
        api_port=8000,
        log_level="INFO",
        migration_lock_timeout_ms=5000,
        worker_heartbeat_interval_seconds=30.0,
    )


class _Harness:
    def __init__(self, tmp_path: Path) -> None:
        self.events: list[str] = []
        self.calls: list[tuple[list[str], dict[str, str]]] = []
        self.exit_code = 0
        self.stderr = b""
        self.instance = tmp_path / "instance"
        self.instance.mkdir()
        self.backup = tmp_path / "backups" / "0123456789abcdef" / "20261120T103005Z"
        self.backup.mkdir(parents=True)
        (self.backup / "database.dump").write_bytes(b"PGDMPxx")
        self.media_root = tmp_path / "media"
        self.artwork_root = tmp_path / "artwork"
        self.plan = SimpleNamespace(
            backup_directory=self.backup,
            manifest=SimpleNamespace(instance_id="0123456789abcdef", started_at="2026-11-20T10:30:05Z"),
            dump_file=self.backup / "database.dump",
            media_directory=self.backup / "media",
            artwork_directory=self.backup / "artwork",
            avatars_directory=self.backup / "avatars",
        )

    async def run(self, argv, environment, timeout_seconds):
        self.events.append("pg_restore")
        self.calls.append((argv, environment))
        return self.exit_code, b"", self.stderr

    async def go(self):
        return await restore_backup(
            self.backup,
            _settings(),
            media_root=self.media_root,
            artwork_root=self.artwork_root,
            run=self.run,
            instance_directory=self.instance,
        )

    @property
    def marker(self) -> Path:
        return self.instance / RESTORE_MARKER_NAME


@pytest.fixture
def harness(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> _Harness:
    h = _Harness(tmp_path)
    real_marker = restore.write_restore_marker

    def validate(directory):
        h.events.append("validate")
        return h.plan

    def marker(instance_directory, plan):
        h.events.append("S1")
        return real_marker(instance_directory, plan)

    real_files = restore.restore_files

    def files(plan, **roots):
        h.events.append("files")
        return real_files(plan, **roots)

    monkeypatch.setattr(restore, "validate_backup", validate)
    monkeypatch.setattr(restore, "write_restore_marker", marker)
    monkeypatch.setattr(restore, "restore_files", files)
    return h


def _write(path: Path, content: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)


def test_argv_is_complete_and_has_no_data_only_jobs_or_password() -> None:
    argv = build_pg_restore_argv("pg_restore", _settings(), Path("/b/database.dump"))
    for required in ("--clean", "--if-exists", "--single-transaction", "--no-password", "db.internal", "5432",
                     "melora_owner", "melora_ci"):
        assert required in argv
    assert "--data-only" not in argv and "--jobs" not in argv and not any(a.startswith("-j") for a in argv)
    assert all(OWNER_PASSWORD not in argument for argument in argv)


async def test_password_is_in_the_environment_and_never_in_argv(harness: _Harness) -> None:
    await harness.go()
    argv, environment = harness.calls[0]
    assert environment["PGPASSWORD"] == OWNER_PASSWORD
    assert all(OWNER_PASSWORD not in argument for argument in argv)


async def test_missing_owner_password_fails_before_touching_anything(harness: _Harness) -> None:
    with pytest.raises(BackupError):
        await restore_backup(harness.backup, _settings(owner_password=None), run=harness.run)
    assert harness.events == [] and not harness.marker.exists()


async def test_steps_run_in_order_validate_s1_database_files(harness: _Harness) -> None:
    await harness.go()
    assert harness.events == ["validate", "S1", "pg_restore", "files"]


async def test_a_failing_pg_restore_is_a_backup_error_and_keeps_the_s1_marker(harness: _Harness) -> None:
    _write(harness.backup / "media" / "a.mp3", b"new")
    harness.exit_code = 1
    harness.stderr = b"boom"
    with pytest.raises(BackupError, match="boom"):
        await harness.go()
    assert harness.marker.exists()
    assert "files" not in harness.events and not harness.media_root.exists()


async def test_s1_marker_is_in_the_instance_directory_and_not_in_the_backup_volume(harness: _Harness) -> None:
    await harness.go()
    assert (harness.instance / RESTORE_MARKER_NAME).is_file()
    assert not (harness.backup / RESTORE_MARKER_NAME).exists()
    assert not (harness.backup.parent / RESTORE_MARKER_NAME).exists()


async def test_a_successful_restore_does_not_delete_the_s1_marker(harness: _Harness) -> None:
    await harness.go()
    assert harness.marker.exists()


async def test_files_are_overwritten_and_extra_files_are_kept(harness: _Harness) -> None:
    _write(harness.backup / "media" / "ab" / "a.mp3", b"from-backup")
    _write(harness.media_root / "ab" / "a.mp3", b"old-content-longer")
    _write(harness.media_root / "ab" / "extra.mp3", b"stays")
    result = await harness.go()
    assert (harness.media_root / "ab" / "a.mp3").read_bytes() == b"from-backup"
    assert (harness.media_root / "ab" / "extra.mp3").read_bytes() == b"stays"
    assert result.files.media == 1


async def test_the_three_sets_go_to_their_roots_and_are_counted(harness: _Harness) -> None:
    _write(harness.backup / "media" / "m.mp3", b"m")
    _write(harness.backup / "artwork" / "x" / "original.jpg", b"a")
    _write(harness.backup / "avatars" / "u" / "original.png", b"v")
    result = await harness.go()
    assert (harness.media_root / "m.mp3").read_bytes() == b"m"
    assert (harness.artwork_root / "x" / "original.jpg").read_bytes() == b"a"
    assert (harness.artwork_root / "avatars" / "u" / "original.png").read_bytes() == b"v"
    assert (result.files.media, result.files.artwork, result.files.avatars) == (1, 1, 1)


async def test_an_absent_set_is_zero_files_and_no_error(harness: _Harness) -> None:
    _write(harness.backup / "media" / "m.mp3", b"m")
    result = await harness.go()
    assert (result.files.artwork, result.files.avatars) == (0, 0)


@POSIX_ONLY
async def test_modes_are_0600_for_files_and_0700_for_directories_including_intermediates(harness: _Harness) -> None:
    # La raiz de caratulas se crea aqui a proposito: `make_directories` exige que su base EXISTA, y en produccion
    # `/data/artwork` es un punto de montaje de volumen, asi que existe siempre. Sin esta linea la prueba fallaba
    # en Linux con ENOENT -- medido el 2026-11-24 en el contenedor, y fallaba igual en el commit anterior, asi que
    # no era una regresion: es que al estar marcada «solo POSIX» no se habia ejecutado NUNCA en ninguna parte. Las
    # otras pruebas no lo notan porque escriben antes en `artwork/...`, que crea la raiz de rebote.
    harness.artwork_root.mkdir(parents=True, exist_ok=True)
    _write(harness.backup / "media" / "a" / "b" / "c.mp3", b"new")
    _write(harness.media_root / "a" / "b" / "c.mp3", b"old")
    (harness.media_root / "a" / "b" / "c.mp3").chmod(0o644)
    _write(harness.backup / "avatars" / "u" / "original.png", b"v")
    await harness.go()
    assert stat.S_IMODE((harness.media_root / "a" / "b" / "c.mp3").stat().st_mode) == 0o600
    # Los directorios nuevos: `avatars` y `avatars/u` los crea la restauracion, nivel a nivel.
    for directory in (harness.artwork_root / "avatars", harness.artwork_root / "avatars" / "u"):
        assert stat.S_IMODE(directory.stat().st_mode) == 0o700
    assert stat.S_IMODE((harness.artwork_root / "avatars" / "u" / "original.png").stat().st_mode) == 0o600


async def test_a_symlink_in_the_backup_is_a_backup_error(harness: _Harness, tmp_path: Path) -> None:
    (harness.backup / "media").mkdir()
    try:
        (harness.backup / "media" / "link").symlink_to(tmp_path)
    except OSError:
        pytest.skip("no se pueden crear enlaces simbolicos aqui")
    with pytest.raises(BackupError):
        await harness.go()


# La copia del arnes se tomo el 2026-11-20 10:30:05Z.
def _pending_marker(harness: _Harness) -> Path:
    return harness.instance / PURGE_PENDING_MARKER_NAME


def _set_watermark(harness: _Harness, content: str) -> None:
    (harness.instance / LAST_PURGE_WATERMARK_NAME).write_text(content, encoding="utf-8")


async def test_a_purge_after_the_backup_writes_the_purge_pending_marker(harness: _Harness) -> None:
    _set_watermark(harness, "2026-11-21T08:00:00+00:00")

    await harness.go()

    assert _pending_marker(harness).is_file()


async def test_a_restore_never_deletes_the_marker_even_when_the_backup_looks_newer_than_the_purge(
    harness: _Harness,
) -> None:
    # Reloj adelantado D al tomar la copia: el volcado es real de T, pero nombre y manifiesto dicen T+D (coherentes).
    # El purgado real fue en T+1, posterior al volcado: el purgado se debe. Una semana despues T+D ya es PASADO, asi
    # que la guarda de fecha futura no dispara, y `last_purge < backup_started` parece «la copia es posterior».
    _set_watermark(harness, "2026-11-21T08:00:00+00:00")
    await harness.go()  # deja un confirmado REAL en disco
    confirmed = _pending_marker(harness).read_text(encoding="utf-8")
    harness.plan.manifest.started_at = "2026-11-22T10:00:00Z"  # coherente y ya pasada (hoy es posterior)

    result = await asyncio.wait_for(harness.go(), timeout=5)

    assert _pending_marker(harness).read_text(encoding="utf-8") == confirmed
    # Y no es muda: la rama final dice que se fio de la fecha declarada por la copia.
    assert result.purge_notice is restore.PurgeNoticeStatus.ASSUMED_AFTER_PURGE
    assert result.purge_last_purge_at == datetime(2026, 11, 21, 8, 0, 0, tzinfo=UTC)


async def test_the_final_branch_is_never_mute_with_a_forward_clock_backup(
    harness: _Harness, caplog: pytest.LogCaptureFixture
) -> None:
    # Escenario del reloj adelantado, sin atacante y con el marcador en disco sembrado: purgado en T+1, copia
    # coherente en T+D ya pasada. Ni marcador nuevo ni borrado, pero registro Y texto para la terminal.
    _set_watermark(harness, "2026-11-21T08:00:00+00:00")
    _pending_marker(harness).write_text("aviso previo", encoding="utf-8")
    harness.plan.manifest.started_at = "2026-11-22T10:00:00Z"

    with caplog.at_level("WARNING", logger="melora.backup.restore"):
        result = await asyncio.wait_for(harness.go(), timeout=5)

    assert _pending_marker(harness).read_text(encoding="utf-8") == "aviso previo"
    assert result.purge_notice is restore.PurgeNoticeStatus.ASSUMED_AFTER_PURGE
    assert "segun su propia fecha declarada" in caplog.text
    message = restore.purge_notice_message(
        result.purge_notice, result.purge_backup_taken_at, result.purge_last_purge_at
    )
    assert message is not None
    assert "reloj" in message and "declara la propia copia" in message
    assert "2026-11-22T10:00:00+00:00" in message and "2026-11-21T08:00:00+00:00" in message
    assert "Si lo dudas" in message and PURGE_COMMAND in message
    assert "ESTÁ PENDIENTE" not in message


async def test_a_restore_does_not_delete_a_seeded_notice_when_the_backup_is_after_the_purge(
    harness: _Harness,
) -> None:
    _set_watermark(harness, "2026-11-19T08:00:00+00:00")
    _pending_marker(harness).write_text("aviso rancio", encoding="utf-8")

    await harness.go()

    assert _pending_marker(harness).read_text(encoding="utf-8") == "aviso rancio"


async def test_no_purge_watermark_never_deletes_a_confirmed_notice(harness: _Harness) -> None:
    # Siembra un confirmado REAL y pierde la marca de agua (volumen recreado): borrar exige saber.
    _set_watermark(harness, "2026-11-21T08:00:00+00:00")
    await harness.go()
    confirmed = _pending_marker(harness).read_text(encoding="utf-8")
    assert f"Ejecuta: {PURGE_COMMAND}" in confirmed
    (harness.instance / LAST_PURGE_WATERMARK_NAME).unlink()

    result = await harness.go()

    assert _pending_marker(harness).read_text(encoding="utf-8") == confirmed
    assert result.purge_notice is restore.PurgeNoticeStatus.NO_WATERMARK


async def test_no_purge_watermark_and_no_marker_leaves_nothing_but_is_not_silent(
    harness: _Harness, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level("WARNING", logger="melora.backup.restore"):
        result = await harness.go()

    assert not _pending_marker(harness).exists()
    assert result.purge_notice is restore.PurgeNoticeStatus.NO_WATERMARK
    # Con el nivel de produccion normal (WARNING) la linea tiene que salir.
    assert "no hay marca de agua" in caplog.text
    assert PURGE_COMMAND in caplog.text


async def test_a_coherent_future_backup_never_deletes_a_confirmed_notice(harness: _Harness) -> None:
    # Reloj adelantado al tomar la copia: nombre y manifiesto coherentes, asi que la validacion la deja pasar.
    _set_watermark(harness, "2026-11-21T08:00:00+00:00")
    await harness.go()
    confirmed = _pending_marker(harness).read_text(encoding="utf-8")
    harness.plan.manifest.started_at = "2099-12-31T23:59:59Z"

    result = await asyncio.wait_for(harness.go(), timeout=5)

    assert _pending_marker(harness).read_text(encoding="utf-8") == confirmed
    # El aviso de «no determinado» se suprimio ante el confirmado, que sigue en disco: benigno, pero la terminal lo dice.
    assert result.purge_notice is restore.PurgeNoticeStatus.UNDETERMINED_NOTICE_LEFT


async def test_a_coherent_future_backup_without_a_prior_notice_writes_the_undetermined_notice(
    harness: _Harness,
) -> None:
    harness.plan.manifest.started_at = "2099-12-31T23:59:59Z"
    _set_watermark(harness, "2026-11-21T08:00:00+00:00")

    result = await harness.go()

    _assert_undetermined_notice(harness, reason_fragment="es futura")
    assert result.purge_notice is restore.PurgeNoticeStatus.UNDETERMINED_NOTICE_LEFT


async def test_a_future_backup_replaces_an_undetermined_notice_and_still_never_clears(harness: _Harness) -> None:
    _set_watermark(harness, "esto no es una fecha")
    await harness.go()
    harness.plan.manifest.started_at = "2099-12-31T23:59:59Z"
    _set_watermark(harness, "2026-11-21T08:00:00+00:00")

    await harness.go()

    _assert_undetermined_notice(harness, reason_fragment="es futura")


async def test_an_unreadable_watermark_is_logged_and_leaves_the_marker_as_it_is(
    harness: _Harness, caplog: pytest.LogCaptureFixture
) -> None:
    _set_watermark(harness, "esto no es una fecha")
    _pending_marker(harness).write_text("aviso", encoding="utf-8")

    with caplog.at_level("ERROR", logger="melora.backup.restore"):
        await harness.go()

    assert _pending_marker(harness).read_text(encoding="utf-8") == "aviso"
    assert "UnreadableWatermarkError" in caplog.text
    assert "esto no es una fecha" not in caplog.text


@pytest.mark.parametrize("started_at", ["no es una fecha", "2026-11-20T10:30:05"])
async def test_an_unusable_backup_date_is_logged_and_leaves_the_marker_as_it_is(
    harness: _Harness, caplog: pytest.LogCaptureFixture, started_at: str
) -> None:
    harness.plan.manifest.started_at = started_at  # mal formada, y valida pero sin zona horaria
    _set_watermark(harness, "2026-11-21T08:00:00+00:00")
    _pending_marker(harness).write_text("aviso", encoding="utf-8")

    with caplog.at_level("ERROR", logger="melora.backup.restore"):
        await harness.go()

    assert _pending_marker(harness).read_text(encoding="utf-8") == "aviso"
    assert "ValueError" in caplog.text


async def test_an_io_error_reading_the_watermark_is_logged_and_leaves_the_marker_as_it_is(
    harness: _Harness, caplog: pytest.LogCaptureFixture
) -> None:
    (harness.instance / LAST_PURGE_WATERMARK_NAME).mkdir()  # leerlo da OSError (PermissionError o IsADirectoryError)
    _pending_marker(harness).write_text("aviso", encoding="utf-8")

    with caplog.at_level("ERROR", logger="melora.backup.restore"):
        await harness.go()

    assert _pending_marker(harness).read_text(encoding="utf-8") == "aviso"
    assert "Error" in caplog.text


def _assert_undetermined_notice(harness: _Harness, *, reason_fragment: str) -> str:
    """Hay aviso (no silencio) y es el de «no se pudo determinar», no el prescriptivo."""
    marker = _pending_marker(harness)
    assert marker.is_file()
    content = marker.read_text(encoding="utf-8")
    assert "NO SE PUDO DETERMINAR" in content
    assert reason_fragment in content
    assert f"Ejecuta: {PURGE_COMMAND}" not in content
    assert "Purgado de datos de Last.fm pendiente" not in content
    return content


async def test_an_unreadable_watermark_without_a_prior_notice_writes_the_undetermined_notice(
    harness: _Harness, caplog: pytest.LogCaptureFixture
) -> None:
    _set_watermark(harness, "esto no es una fecha")

    with caplog.at_level("ERROR", logger="melora.backup.restore"):
        await harness.go()

    content = _assert_undetermined_notice(harness, reason_fragment="no es una fecha valida")
    assert "esto no es una fecha" not in content
    assert harness.events[-1] == "files"


async def test_a_future_watermark_beyond_the_tolerance_writes_the_undetermined_notice(harness: _Harness) -> None:
    _set_watermark(harness, "2099-01-01T00:00:00+00:00")

    await harness.go()

    _assert_undetermined_notice(harness, reason_fragment="esta en el futuro")


async def test_an_unusable_backup_date_without_a_prior_notice_writes_the_undetermined_notice(
    harness: _Harness,
) -> None:
    harness.plan.manifest.started_at = "no es una fecha"
    _set_watermark(harness, "2026-11-21T08:00:00+00:00")

    await harness.go()

    content = _assert_undetermined_notice(harness, reason_fragment="la fecha de la copia restaurada no se pudo leer")
    assert "no es una fecha" not in content


async def test_a_watermark_that_is_a_directory_without_a_prior_notice_writes_the_undetermined_notice(
    harness: _Harness,
) -> None:
    # El motivo cambio al acotar el lector (2026-11-24): un directorio ya NO llega como error de E/S, porque
    # `read_last_purge_watermark` comprueba con `lstat` que sea un fichero corriente ANTES de abrir -- lo que
    # ademas impide que una FIFO plantada aqui cuelgue la restauracion para siempre. El comportamiento que
    # importa no cambia (se deja el aviso de «no se pudo determinar»); lo que mejora es el motivo, que ahora
    # dice QUE pasa y no solo que no se pudo leer.
    (harness.instance / LAST_PURGE_WATERMARK_NAME).mkdir()

    await harness.go()

    _assert_undetermined_notice(harness, reason_fragment="no es un fichero corriente")


async def test_the_determined_and_undetermined_notices_use_different_texts(harness: _Harness) -> None:
    _set_watermark(harness, "2026-11-21T08:00:00+00:00")
    await harness.go()
    determined = _pending_marker(harness).read_text(encoding="utf-8")
    _pending_marker(harness).unlink()
    _set_watermark(harness, "2099-01-01T00:00:00+00:00")
    await harness.go()
    undetermined = _pending_marker(harness).read_text(encoding="utf-8")

    assert f"Ejecuta: {PURGE_COMMAND}" in determined
    assert f"Ejecuta: {PURGE_COMMAND}" not in undetermined
    assert "NO SE PUDO DETERMINAR" in undetermined and "NO SE PUDO DETERMINAR" not in determined


async def test_a_confirmed_notice_replaces_the_undetermined_one_from_an_earlier_restore(
    harness: _Harness, caplog: pytest.LogCaptureFixture
) -> None:
    # Secuencia real, SIN borrar el marcador entre las dos restauraciones.
    _set_watermark(harness, "esto no es una fecha")
    await harness.go()  # A: no comparable
    assert "NO SE PUDO DETERMINAR" in _pending_marker(harness).read_text(encoding="utf-8")

    harness.plan.manifest.started_at = "2026-11-15T10:00:00+00:00"  # B: otra copia, anterior al purgado
    _set_watermark(harness, "2026-11-21T08:00:00+00:00")
    with caplog.at_level("WARNING"):
        await harness.go()

    content = _pending_marker(harness).read_text(encoding="utf-8")
    assert f"Ejecuta: {PURGE_COMMAND}" in content
    assert "NO SE PUDO DETERMINAR" not in content
    assert "copia restaurada tomada: 2026-11-15T10:00:00+00:00" in content
    assert "purge_pending_marker.replaced" in caplog.text


async def test_a_suppressed_notice_leaves_a_trace(harness: _Harness, caplog: pytest.LogCaptureFixture) -> None:
    _set_watermark(harness, "2026-11-21T08:00:00+00:00")
    await harness.go()

    with caplog.at_level("WARNING"):
        await harness.go()

    assert "purge_pending_marker.suppressed" in caplog.text


async def test_the_confirmed_path_logs_written_then_not_written_without_claiming_a_cause(
    harness: _Harness, caplog: pytest.LogCaptureFixture
) -> None:
    _set_watermark(harness, "2026-11-21T08:00:00+00:00")
    with caplog.at_level("WARNING", logger="melora.backup.restore"):
        await harness.go()
    assert "aviso escrito" in caplog.text
    assert "NO escrito" not in caplog.text

    caplog.clear()
    _pending_marker(harness).write_text("fichero de tipo desconocido", encoding="utf-8")
    with caplog.at_level("WARNING", logger="melora.backup.restore"):
        await harness.go()
    assert "NO quedo en disco" in caplog.text
    assert "esta PENDIENTE" in caplog.text
    assert "ya habia uno confirmado" not in caplog.text


async def test_two_undetermined_restores_in_a_row_leave_the_notice_of_the_last_one(harness: _Harness) -> None:
    _set_watermark(harness, "esto no es una fecha")
    await harness.go()
    harness.plan.manifest.started_at = "2026-11-15T10:00:00+00:00"

    await harness.go()

    assert "copia restaurada tomada: 2026-11-15T10:00:00+00:00" in _pending_marker(harness).read_text(encoding="utf-8")


async def test_the_undetermined_log_is_written_after_and_says_what_happened(
    harness: _Harness, caplog: pytest.LogCaptureFixture
) -> None:
    _set_watermark(harness, "2026-11-21T08:00:00+00:00")
    await harness.go()  # deja un aviso confirmado
    _set_watermark(harness, "esto no es una fecha")

    with caplog.at_level("WARNING"):
        await harness.go()

    assert "NO escrito" not in caplog.text
    assert "ya en disco" in caplog.text
    assert "suppressed kind=no-determinado existing=confirmado" in caplog.text


async def test_a_failure_writing_the_undetermined_notice_does_not_abort_the_restore(
    harness: _Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    _set_watermark(harness, "esto no es una fecha")
    real_open = os.open

    def failing_open(path, *args, **kwargs):
        if Path(path).name == PURGE_PENDING_MARKER_NAME:
            raise PermissionError("sin permiso")
        return real_open(path, *args, **kwargs)

    monkeypatch.setattr(os, "open", failing_open)

    result = await harness.go()

    monkeypatch.undo()
    assert result.files is not None
    assert harness.events[-1] == "files"


async def test_a_failure_writing_the_warning_does_not_abort_the_restore(
    harness: _Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    _set_watermark(harness, "2026-11-21T08:00:00+00:00")
    real_open = os.open

    def failing_open(path, *args, **kwargs):
        if Path(path).name == PURGE_PENDING_MARKER_NAME:
            raise PermissionError("sin permiso")
        return real_open(path, *args, **kwargs)

    monkeypatch.setattr(os, "open", failing_open)

    result = await harness.go()

    monkeypatch.undo()
    assert result.files is not None
    assert harness.events[-1] == "files"
    assert not _pending_marker(harness).exists()


def test_the_dump_date_format_is_read_back_as_the_same_aware_instant() -> None:
    # Con la forma real del volcado: `fromisoformat` solo acepta la `Z` final desde Python 3.12. Si esto se rompe,
    # TODA restauracion caeria en la rama de «fecha ilegible» y el aviso no aparecería nunca, en silencio.
    moment = datetime(2026, 11, 20, 10, 30, 5, tzinfo=UTC)

    parsed = datetime.fromisoformat(_iso(moment))

    assert parsed.tzinfo is not None
    assert parsed == moment


async def test_a_backup_date_in_the_dump_format_is_compared_and_writes_the_warning(harness: _Harness) -> None:
    harness.plan.manifest.started_at = _iso(datetime(2026, 11, 20, 10, 30, 5, tzinfo=UTC))
    _set_watermark(harness, "2026-11-20T10:30:06+00:00")

    await harness.go()

    assert _pending_marker(harness).is_file()


async def test_the_purge_pending_marker_is_settled_after_the_database_and_before_the_files(
    harness: _Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    def settle(*args):
        harness.events.append("marker")
        return restore.PurgeNoticeOutcome(restore.PurgeNoticeStatus.SETTLED)

    monkeypatch.setattr(restore, "_settle_purge_pending_marker", settle)

    await harness.go()

    assert harness.events == ["validate", "S1", "pg_restore", "marker", "files"]


def _failing(error: BaseException):
    def fail(*args, **kwargs):
        raise error

    return fail


@pytest.mark.parametrize("error", [RuntimeError("boom"), TypeError("futuro"), OverflowError("fecha")])
async def test_an_unexpected_error_in_the_marker_does_not_abort_the_restore_and_is_reported(
    harness: _Harness, monkeypatch: pytest.MonkeyPatch, error: Exception
) -> None:
    _set_watermark(harness, "2026-11-21T08:00:00+00:00")
    monkeypatch.setattr(restore, "read_last_purge_watermark", _failing(error))

    result = await harness.go()

    assert harness.events[-1] == "files"
    assert result.purge_notice is restore.PurgeNoticeStatus.FAILED
    # El ultimo recurso dejo el aviso de «no se pudo determinar».
    assert _pending_marker(harness).is_file()


async def test_when_the_last_resort_also_fails_the_restore_still_finishes(
    harness: _Harness, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(restore, "read_last_purge_watermark", _failing(RuntimeError("boom")))
    monkeypatch.setattr(restore, "write_purge_undetermined_marker", _failing(TypeError("tambien")))
    monkeypatch.setattr(restore, "write_purge_pending_marker", _failing(TypeError("tambien")))

    result = await harness.go()

    assert harness.events[-1] == "files"
    assert result.purge_notice is restore.PurgeNoticeStatus.FAILED
    assert "tampoco se pudo dejar el aviso" in caplog.text


async def test_the_last_resort_does_not_depend_on_any_date(
    harness: _Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[dict] = []
    monkeypatch.setattr(restore, "read_last_purge_watermark", _failing(RuntimeError("boom")))
    monkeypatch.setattr(restore, "write_purge_undetermined_marker", lambda *a, **kw: calls.append(kw) or MarkerOnDisk.WRITTEN)

    await harness.go()

    assert [call["backup_taken_at"] for call in calls] == [None]


async def test_a_failed_confirmed_write_is_not_settled_and_the_files_still_restore(
    harness: _Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    _set_watermark(harness, "2026-11-21T08:00:00+00:00")
    monkeypatch.setattr(restore, "write_purge_pending_marker", lambda *a, **kw: MarkerOnDisk.NOT_PERSISTED)

    result = await harness.go()

    # La obligacion es CIERTA (se comprobo): estado propio, con las dos fechas, distinto del de «no se pudo determinar».
    assert result.purge_notice is restore.PurgeNoticeStatus.OWED_NOT_WRITTEN
    assert result.purge_backup_taken_at == datetime(2026, 11, 20, 10, 30, 5, tzinfo=UTC)
    assert result.purge_last_purge_at == datetime(2026, 11, 21, 8, 0, 0, tzinfo=UTC)
    assert harness.events[-1] == "files"


def test_the_owed_message_is_unconditional_and_names_both_dates_and_the_command() -> None:
    message = restore.purge_notice_message(
        restore.PurgeNoticeStatus.OWED_NOT_WRITTEN,
        datetime(2026, 11, 20, 10, 30, 5, tzinfo=UTC),
        datetime(2026, 11, 21, 8, 0, 0, tzinfo=UTC),
    )

    assert message is not None
    assert "2026-11-20T10:30:05+00:00" in message
    assert "2026-11-21T08:00:00+00:00" in message
    assert "ESTÁ PENDIENTE" in message
    assert PURGE_COMMAND in message
    assert "Si hubo" not in message
    assert "no se pudo comprobar" not in message


def test_the_undetermined_message_stays_conditional() -> None:
    message = restore.purge_notice_message(restore.PurgeNoticeStatus.NOT_WRITTEN, None, None)

    assert message is not None
    assert "Si hubo" in message


async def test_an_unrecognised_marker_on_disk_makes_the_real_suppression_owed_not_written(harness: _Harness) -> None:
    # Sin dobles: el modulo del marcador suprime ante un fichero de tipo desconocido, que NO es un aviso.
    _set_watermark(harness, "2026-11-21T08:00:00+00:00")
    _pending_marker(harness).write_text("tipo-de-aviso: inventado\n", encoding="utf-8")

    result = await harness.go()

    assert result.purge_notice is restore.PurgeNoticeStatus.OWED_NOT_WRITTEN


async def test_two_restores_in_a_row_with_the_same_confirmed_notice_do_not_warn_the_second_time(
    harness: _Harness,
) -> None:
    _set_watermark(harness, "2026-11-21T08:00:00+00:00")

    first = await harness.go()
    confirmed = _pending_marker(harness).read_text(encoding="utf-8")
    second = await harness.go()

    assert first.purge_notice is restore.PurgeNoticeStatus.NOTICE_WRITTEN
    # El confirmado ya esta en disco y se conserva, pero la obligacion sigue siendo cierta: la terminal la repite.
    assert second.purge_notice is restore.PurgeNoticeStatus.NOTICE_WRITTEN
    assert _pending_marker(harness).read_text(encoding="utf-8") == confirmed


@pytest.mark.parametrize("seeded", ["none", "confirmed", "unknown-kind"])
async def test_a_failure_in_the_files_still_reports_an_unsettled_notice_in_the_error(
    harness: _Harness, monkeypatch: pytest.MonkeyPatch, seeded: str
) -> None:
    _set_watermark(harness, "2026-11-21T08:00:00+00:00")
    if seeded == "confirmed":
        await harness.go()  # deja un confirmado real: la siguiente escritura se suprime, y es benigno
    elif seeded == "unknown-kind":
        _pending_marker(harness).write_text("tipo-de-aviso: inventado\n", encoding="utf-8")
    monkeypatch.setattr(restore, "restore_files", _failing(OSError("disco lleno")))

    with pytest.raises(BackupError) as caught:
        await harness.go()

    is_unsettled = seeded == "unknown-kind"
    assert ("ATENCIÓN" in str(caught.value)) is is_unsettled
    assert PURGE_COMMAND in str(caught.value) or not is_unsettled
    assert ("ESTÁ PENDIENTE" in str(caught.value)) is is_unsettled


async def test_a_settled_notice_adds_nothing_to_a_files_error(harness: _Harness, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(restore, "restore_files", _failing(BackupError("no se pudo restaurar x")))

    with pytest.raises(BackupError, match="no se pudo restaurar x") as caught:
        await harness.go()

    assert "ATENCIÓN" not in str(caught.value)


async def test_a_configuration_error_resolving_the_roots_fails_before_touching_anything(
    harness: _Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    from melora.platform import config
    from melora.platform.errors import ConfigurationError

    monkeypatch.setattr(config, "load_artwork_root", _failing(ConfigurationError("sin raiz de caratulas")))
    _set_watermark(harness, "2026-11-21T08:00:00+00:00")

    with pytest.raises(ConfigurationError):
        await asyncio.wait_for(
            restore_backup(
                harness.backup, _settings(), media_root=harness.media_root, run=harness.run,
                instance_directory=harness.instance,
            ),
            timeout=5,
        )

    # Ni S1, ni pg_restore, ni aviso: la base no se toco, asi que no hay aviso que se pueda perder.
    assert harness.events == []
    assert not harness.marker.exists()
    assert not _pending_marker(harness).exists()


async def test_the_last_resort_is_suppressed_by_a_confirmed_notice_on_disk(
    harness: _Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    _set_watermark(harness, "2026-11-21T08:00:00+00:00")
    await harness.go()
    confirmed = _pending_marker(harness).read_text(encoding="utf-8")
    monkeypatch.setattr(restore, "read_last_purge_watermark", _failing(RuntimeError("boom")))

    result = await harness.go()

    assert result.purge_notice is restore.PurgeNoticeStatus.FAILED
    assert _pending_marker(harness).read_text(encoding="utf-8") == confirmed


@pytest.fixture
def cli_restore_environment(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    from melora.backup.new_instance_assessment import NewInstanceAssessment
    from melora.entrypoints import cli

    # La carpeta de media real y la base de destino dependen de la maquina: se usa una carpeta propia y
    # se sustituye la valoracion del destino, que abre la base.
    media = tmp_path / "cli-media"
    media.mkdir()
    monkeypatch.setattr("melora.media.servable_audio.DEFAULT_MEDIA_ROOT", media)
    monkeypatch.setattr(cli, "_assess_restore_destination", lambda *args, **kwargs: NewInstanceAssessment(None, "prueba"))
    # La autenticacion de la copia con la clave maestra tiene su propio fichero de pruebas; aqui los manifiestos son
    # simulados y no llevan exportacion firmada.
    monkeypatch.setattr(cli, "_authenticated_copy_instance_id", lambda *args, **kwargs: "x")


@pytest.mark.usefixtures("cli_restore_environment")
@pytest.mark.parametrize(
    ("notice", "exit_code"),
    [
        ("settled", 0),
        ("notice_written", 0),
        ("failed", 3),
        ("not_written", 3),
        ("owed_not_written", 3),
        ("no_watermark", 0),
        ("assumed_after_purge", 0),
        ("undetermined_notice_left", 0),
    ],
)
def test_the_cli_exit_code_is_3_when_the_notice_is_not_settled(
    harness: _Harness, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], notice: str, exit_code: int
) -> None:
    from argparse import Namespace

    from melora.backup import restore_guard, restore_plan
    from melora.entrypoints import cli

    status = restore.PurgeNoticeStatus[notice.upper()]
    plan = SimpleNamespace(
        manifest=SimpleNamespace(
            instance_id="x", finished_at="f", database=SimpleNamespace(alembic_revision="r")
        ),
    )

    async def zero_connections(engine, settings):
        return 0

    async def fake_restore(directory, settings):
        files = SimpleNamespace(media=0, artwork=0, avatars=0)
        return SimpleNamespace(
            plan=plan,
            files=files,
            purge_notice=status,
            purge_backup_taken_at=datetime(2026, 11, 20, 10, 30, 5, tzinfo=UTC),
            purge_last_purge_at=datetime(2026, 11, 21, 8, 0, 0, tzinfo=UTC),
        )

    monkeypatch.setattr(restore_plan, "validate_backup", lambda directory: plan)
    monkeypatch.setattr(restore_guard, "count_application_connections", zero_connections)
    monkeypatch.setattr(restore, "restore_backup", fake_restore)

    code = cli._restore(_settings(), Namespace(backup_directory=str(harness.backup), yes=True))

    captured = capsys.readouterr()
    assert code == exit_code
    assert ("ATENCIÓN" in captured.err) is (exit_code == 3)
    assert ("ESTÁ PENDIENTE" in captured.err) is (notice == "owed_not_written")
    assert ("Si hubo" in captured.err) is (notice in ("failed", "not_written"))
    # Sin marca de agua: linea informativa en stdout, no una orden, y salida 0.
    assert ("no tiene marca de agua" in captured.out) is (notice == "no_watermark")
    # Las dos ramas antes mudas hablan en stdout, condicionales y sin «ATENCION», y salen 0.
    assert ("declara la propia copia" in captured.out) is (notice == "assumed_after_purge")
    assert ("ningún proceso se lo muestra" in captured.out) is (notice == "undetermined_notice_left")
    assert ("Pendiente anotado" in captured.out) is (notice == "notice_written")
    assert "ESTÁ PENDIENTE" not in captured.out


async def test_a_written_confirmed_notice_is_said_in_the_terminal_text_with_the_purge_date(
    harness: _Harness, caplog: pytest.LogCaptureFixture
) -> None:
    # Marcador y marca de agua en disco de verdad: purgado posterior a la copia, aviso escrito por el modulo real.
    _set_watermark(harness, "2026-11-21T08:00:00+00:00")

    result = await asyncio.wait_for(harness.go(), timeout=5)

    assert _pending_marker(harness).is_file()
    assert result.purge_notice is restore.PurgeNoticeStatus.NOTICE_WRITTEN
    message = restore.purge_notice_message(
        result.purge_notice, result.purge_backup_taken_at, result.purge_last_purge_at
    )
    assert message is not None
    assert "2026-11-21T08:00:00+00:00" in message and "2026-11-20T10:30:05+00:00" in message
    assert "registrado en disco" in message and PURGE_COMMAND in message
    assert "Si hubo" not in message and "ESTÁ PENDIENTE" not in message


@pytest.mark.usefixtures("cli_restore_environment")
def test_a_files_failure_with_the_notice_not_left_exits_3_not_1(
    harness: _Harness, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # Base restaurada + obligacion sin dejar (tipo desconocido en disco) + ficheros que fallan: de punta a punta.
    from argparse import Namespace

    from melora.backup import restore_guard, restore_plan
    from melora.entrypoints import cli

    _set_watermark(harness, "2026-11-21T08:00:00+00:00")
    _pending_marker(harness).write_text("tipo-de-aviso: inventado\n", encoding="utf-8")
    monkeypatch.setattr(restore, "restore_files", _failing(BackupError("no se pudo restaurar x")))
    cli_plan = SimpleNamespace(
        manifest=SimpleNamespace(instance_id="x", finished_at="f", database=SimpleNamespace(alembic_revision="r"))
    )

    async def zero_connections(engine, settings):
        return 0

    original_restore_backup = restore.restore_backup

    async def real_restore(directory, settings):
        return await original_restore_backup(
            harness.backup, _settings(), media_root=harness.media_root, artwork_root=harness.artwork_root,
            run=harness.run, instance_directory=harness.instance,
        )

    monkeypatch.setattr(restore_plan, "validate_backup", lambda directory: cli_plan)
    monkeypatch.setattr(restore_guard, "count_application_connections", zero_connections)
    monkeypatch.setattr(restore, "restore_backup", real_restore)

    code = cli._restore(_settings(), Namespace(backup_directory=str(harness.backup), yes=True))

    captured = capsys.readouterr()
    assert code == 3
    assert "no se pudo restaurar x" in captured.err and "ESTÁ PENDIENTE" in captured.err


@pytest.mark.parametrize(
    ("watermark", "notice_text"),
    [
        ("2026-11-21T08:00:00+00:00", "Pendiente anotado"),  # NOTICE_WRITTEN
        ("2026-11-19T08:00:00+00:00", "se dio por posterior"),  # ASSUMED_AFTER_PURGE
    ],
)
async def test_a_files_failure_after_the_database_is_restored_is_incomplete_whatever_the_notice(
    harness: _Harness, monkeypatch: pytest.MonkeyPatch, watermark: str, notice_text: str
) -> None:
    # El discriminador es el avance destructivo: con la base restaurada, ni siquiera un aviso bien dejado hace
    # que el fallo sea «repetible» (codigo 1).
    _set_watermark(harness, watermark)
    monkeypatch.setattr(restore, "restore_files", _failing(BackupError("no se pudo restaurar x")))

    with pytest.raises(restore.RestoreIncompleteAfterDatabaseError) as caught:
        await harness.go()

    assert "no se pudo restaurar x" in str(caught.value)
    assert notice_text in str(caught.value)


@pytest.mark.usefixtures("cli_restore_environment")
def test_an_incomplete_restore_exits_3_from_the_cli_even_with_the_notice_left(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from argparse import Namespace

    from melora.backup import restore_guard, restore_plan
    from melora.entrypoints import cli

    cli_plan = SimpleNamespace(
        manifest=SimpleNamespace(instance_id="x", finished_at="f", database=SimpleNamespace(alembic_revision="r"))
    )

    async def zero_connections(engine, settings):
        return 0

    async def incomplete(directory, settings):
        raise restore.RestoreIncompleteAfterDatabaseError("no se pudo restaurar x")

    monkeypatch.setattr(restore_plan, "validate_backup", lambda directory: cli_plan)
    monkeypatch.setattr(restore_guard, "count_application_connections", zero_connections)
    monkeypatch.setattr(restore, "restore_backup", incomplete)

    code = cli._restore(_settings(), Namespace(backup_directory="x", yes=True))

    assert code == 3
    assert "Restauración incompleta" in capsys.readouterr().err


@pytest.mark.parametrize("error", [asyncio.CancelledError(), KeyboardInterrupt()])
async def test_the_guard_does_not_swallow_cancellation_or_keyboard_interrupt(
    harness: _Harness, monkeypatch: pytest.MonkeyPatch, error: BaseException
) -> None:
    # Sin tope, una prueba de cancelacion se cuelga en vez de dar rojo.
    monkeypatch.setattr(restore, "read_last_purge_watermark", _failing(error))

    with pytest.raises(type(error)):
        await asyncio.wait_for(asyncio.to_thread(restore._settle_purge_pending_marker, harness.instance, "2026-11-20T10:30:05Z"), timeout=5)


async def test_the_normal_path_does_not_fire_the_last_resort(
    harness: _Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Sin esto, un `TypeError` futuro se disfrazaria de aviso «no determinado» y nadie lo veria.
    _set_watermark(harness, "2026-11-19T08:00:00+00:00")
    calls: list[dict] = []
    monkeypatch.setattr(restore, "write_purge_undetermined_marker", lambda *a, **kw: calls.append(kw) or MarkerOnDisk.WRITTEN)

    result = await harness.go()

    assert calls == []
    assert result.purge_notice is restore.PurgeNoticeStatus.ASSUMED_AFTER_PURGE


class _AutoImportRun:
    """Entorno de `melora restore` con la importacion automatica del diario: disco real en tmp_path, resto simulado."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, *, is_new: bool, records_lost: int) -> None:
        from melora.backup import restore_guard, restore_plan
        from melora.backup.new_instance_assessment import NewInstanceAssessment
        from melora.entrypoints import cli
        from melora.platform import config
        from melora.platform.security_journal.checkpoint import (
            CHECKPOINT_FILE_NAME,
            CheckpointReading,
            CheckpointState,
            UnverifiableReason,
        )
        from melora.platform.security_journal.writer import journal_path

        self.cli = cli
        self.checkpoint_present_at_validation: bool | None = None
        self.instance = tmp_path / "instance"
        self.keyring_dir = tmp_path / "keyring"
        self.instance.mkdir()
        self.keyring_dir.mkdir()
        self.journal = journal_path(self.instance)
        self.checkpoint = self.keyring_dir / CHECKPOINT_FILE_NAME
        self.journal.write_text("journal_initialized\n", encoding="utf-8")
        self.checkpoint.write_text("checkpoint", encoding="utf-8")
        self.imports: list[int] = []
        self.validations = 0
        self.purge_notice = restore.PurgeNoticeStatus.SETTLED
        self.manifest = SimpleNamespace(
            instance_id="x", finished_at="f", database=SimpleNamespace(alembic_revision="r"), journal_export={"lines": 1}
        )
        plan = SimpleNamespace(manifest=self.manifest)

        monkeypatch.setattr(config, "security_journal_directory", lambda: self.instance)
        monkeypatch.setattr(config, "security_journal_checkpoint_directory", lambda: self.keyring_dir)
        verdict = SimpleNamespace(is_new_instance=True) if is_new else None
        monkeypatch.setattr(cli, "_assess_restore_destination", lambda *a, **k: NewInstanceAssessment(verdict, None))
        monkeypatch.setattr(restore_plan, "validate_backup", lambda directory: plan)
        monkeypatch.setattr(restore_plan, "check_journal_export", lambda directory, manifest: tmp_path / "export")
        from melora.platform import keyring as keyring_module
        from melora.platform.security_journal import checkpoint as checkpoint_module

        self.keyring: object | None = object()
        self.keyring_loads = 0
        self.checkpoint_reading = CheckpointReading(
            CheckpointState.UNVERIFIABLE, reason=UnverifiableReason.OTHER_INSTANCE
        )
        self.checkpoint_state = CheckpointState.ABSENT
        self.read_checkpoint_calls: list[str] = []

        def fake_load_keyring_if_present(keyring_settings):
            self.keyring_loads += 1
            return self.keyring

        def fake_read_checkpoint(path, keyring, instance_id):
            self.read_checkpoint_calls.append(instance_id)
            return self.checkpoint_reading

        monkeypatch.setattr(keyring_module, "load_keyring_if_present", fake_load_keyring_if_present)
        monkeypatch.setattr(config, "load_keyring_settings", lambda: object())
        monkeypatch.setattr(checkpoint_module, "read_checkpoint", fake_read_checkpoint)

        async def zero_connections(engine, settings):
            return 0

        async def fake_restore(directory, settings):
            return SimpleNamespace(
                plan=plan,
                files=SimpleNamespace(media=0, artwork=0, avatars=0),
                purge_notice=self.purge_notice,
                purge_backup_taken_at=datetime(2026, 11, 20, 10, 30, 5, tzinfo=UTC),
                purge_last_purge_at=datetime(2026, 11, 21, 8, 0, 0, tzinfo=UTC),
            )

        async def fake_validate(settings, keyring, export_file, export_block):
            self.validations += 1
            self.checkpoint_present_at_validation = self.checkpoint.exists()
            return SimpleNamespace(records_lost=records_lost)

        self.checkpoint_left_contradicting = False

        async def fake_import(settings, keyring, export_file, export_block, acknowledged):
            self.imports.append(acknowledged)
            return SimpleNamespace(
                lines_imported=1,
                last_generation=1,
                checkpoint_left_contradicting=self.checkpoint_left_contradicting,
                checkpoint_state=self.checkpoint_state,
                checkpoint_set_aside=False,
            )

        monkeypatch.setattr(restore_guard, "count_application_connections", zero_connections)
        monkeypatch.setattr(restore, "restore_backup", fake_restore)
        monkeypatch.setattr(cli, "_validate_journal_import", fake_validate)
        monkeypatch.setattr(cli, "_run_journal_import", fake_import)

        self.backup_name = "copia"
        self.audit_summaries: list = []
        self.audit_failure: BaseException | None = None

        async def fake_record_audit(settings, summary):
            if self.audit_failure is not None:
                raise self.audit_failure
            self.audit_summaries.append(summary)

        monkeypatch.setattr(cli, "_record_journal_import_new_instance_audit", fake_record_audit)

    def run(self) -> int:
        from argparse import Namespace

        return self.cli._restore(_settings(), Namespace(backup_directory=self.backup_name, yes=True))

    def set_aside_names(self, directory: Path) -> list[str]:
        return [path.name for path in directory.iterdir() if ".replaced-by-restore-" in path.name]


@pytest.fixture
def auto_import(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    from melora.backup.new_instance_assessment import NewInstanceAssessment  # noqa: F401

    media = tmp_path / "cli-media"
    media.mkdir()
    monkeypatch.setattr("melora.media.servable_audio.DEFAULT_MEDIA_ROOT", media)
    from melora.entrypoints import cli

    monkeypatch.setattr(cli, "_authenticated_copy_instance_id", lambda *args, **kwargs: "x")
    options = getattr(request, "param", {})
    return _AutoImportRun(
        monkeypatch, tmp_path, is_new=options.get("is_new", True), records_lost=options.get("records_lost", 0)
    )


def test_a_new_instance_without_loss_imports_the_journal_and_sets_aside_the_destination_files(
    auto_import: _AutoImportRun,
) -> None:
    code = auto_import.run()

    assert code == 0
    assert auto_import.imports == [0]
    assert not auto_import.journal.exists() and not auto_import.checkpoint.exists()
    (journal_aside,) = auto_import.set_aside_names(auto_import.instance)
    (checkpoint_aside,) = auto_import.set_aside_names(auto_import.keyring_dir)
    assert (auto_import.instance / journal_aside).read_text(encoding="utf-8") == "journal_initialized\n"
    assert (auto_import.keyring_dir / checkpoint_aside).read_text(encoding="utf-8") == "checkpoint"


def test_a_successful_automatic_import_records_one_audit_entry_with_the_facts(auto_import: _AutoImportRun) -> None:
    auto_import.backup_name = "20261120T103005Z"

    code = auto_import.run()

    assert code == 0
    (summary,) = auto_import.audit_summaries
    assert summary.as_json() == {
        "copy_instance_id": "x",
        "lines_imported_count": 1,
        "last_generation": 1,
        "checkpoint_state_at_import": "absent",
        "freshness_proven": False,
        "backup_mark": datetime(2026, 11, 20, 10, 30, 5, tzinfo=UTC).isoformat(),
    }


def test_a_usable_checkpoint_of_the_copy_records_the_freshness_as_proven(auto_import: _AutoImportRun) -> None:
    from melora.platform.security_journal.checkpoint import CheckpointState

    auto_import.checkpoint_state = CheckpointState.USABLE

    assert auto_import.run() == 0

    (summary,) = auto_import.audit_summaries
    facts = summary.as_json()
    assert facts["freshness_proven"] is True and facts["checkpoint_state_at_import"] == "usable"


def test_a_copy_name_that_is_not_a_mark_records_no_date_instead_of_inventing_one(
    auto_import: _AutoImportRun,
) -> None:
    assert auto_import.run() == 0

    (summary,) = auto_import.audit_summaries
    assert "backup_mark" not in summary.as_json()


def test_unproven_freshness_after_the_automatic_import_raises_the_notice_with_the_copy_mark(
    auto_import: _AutoImportRun,
) -> None:
    from melora.backup.restore_notice_marker import RestoreNoticeState, read_restore_notice

    auto_import.backup_name = "20261120T103005Z"

    assert auto_import.run() == 0

    notice = read_restore_notice(auto_import.instance)
    assert notice.state is RestoreNoticeState.RAISED
    assert notice.backup_mark == datetime(2026, 11, 20, 10, 30, 5, tzinfo=UTC)


def test_unproven_freshness_with_a_copy_name_that_is_not_a_mark_raises_the_notice_without_a_date(
    auto_import: _AutoImportRun,
) -> None:
    from melora.backup.restore_notice_marker import RestoreNoticeState, read_restore_notice

    assert auto_import.run() == 0

    notice = read_restore_notice(auto_import.instance)
    assert notice.state is RestoreNoticeState.RAISED and notice.backup_mark is None


def test_proven_freshness_withdraws_the_notice_of_an_earlier_restore(auto_import: _AutoImportRun) -> None:
    from melora.backup.restore_notice_marker import RestoreNoticeState, raise_restore_notice, read_restore_notice
    from melora.platform.security_journal.checkpoint import CheckpointState

    raise_restore_notice(auto_import.instance, datetime(2026, 11, 1, tzinfo=UTC), None)
    auto_import.checkpoint_state = CheckpointState.USABLE

    assert auto_import.run() == 0

    assert read_restore_notice(auto_import.instance).state is RestoreNoticeState.NONE


def test_a_failure_raising_the_notice_still_audits_exits_3_and_prints_only_the_exception_class(
    auto_import: _AutoImportRun, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from melora.backup import restore_notice_marker

    def failing(*args, **kwargs):
        raise OSError("detalle-secreto-de-disco")

    monkeypatch.setattr(restore_notice_marker, "raise_restore_notice", failing)
    auto_import.backup_name = "20261120T103005Z"

    code = auto_import.run()

    captured = capsys.readouterr()
    assert code == 3
    assert len(auto_import.audit_summaries) == 1
    assert "NO quedó puesto" in captured.err
    assert "OSError" in captured.err
    assert "2026-11-20" in captured.err
    assert "detalle-secreto" not in captured.err + captured.out


def test_a_failure_withdrawing_the_notice_exits_3_and_says_it_can_be_dismissed(
    auto_import: _AutoImportRun, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from melora.backup import restore_notice_marker
    from melora.platform.security_journal.checkpoint import CheckpointState

    def failing(*args, **kwargs):
        raise OSError("detalle-secreto-de-disco")

    monkeypatch.setattr(restore_notice_marker, "withdraw_restore_notice", failing)
    auto_import.checkpoint_state = CheckpointState.USABLE

    code = auto_import.run()

    captured = capsys.readouterr()
    assert code == 3
    assert len(auto_import.audit_summaries) == 1
    assert "Se descarta desde Administración" in captured.err
    assert "operador" in captured.err and "volumen de instancia" in captured.err
    assert "detalle-secreto" not in captured.err + captured.out


def test_a_failed_notice_and_a_failed_audit_and_a_contradicting_checkpoint_print_all_three_remedies(
    auto_import: _AutoImportRun, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from melora.backup import restore_notice_marker

    def failing(*args, **kwargs):
        raise OSError("detalle-secreto-de-disco")

    monkeypatch.setattr(restore_notice_marker, "raise_restore_notice", failing)
    auto_import.checkpoint_left_contradicting = True
    auto_import.audit_failure = RuntimeError("detalle-secreto-de-postgres")

    code = auto_import.run()

    err = capsys.readouterr().err
    assert code == 3
    assert "no hay apunte de auditoría" in err
    assert auto_import.cli._CONTRADICTING_CHECKPOINT_REMEDY in err
    assert "NO quedó puesto" in err
    assert "detalle-secreto" not in err


def test_an_interruption_settling_the_notice_exits_3_as_a_journal_written_without_audit(
    auto_import: _AutoImportRun, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from melora.backup import restore_notice_marker

    def interrupted(*args, **kwargs):
        raise KeyboardInterrupt("detalle-secreto")

    monkeypatch.setattr(restore_notice_marker, "raise_restore_notice", interrupted)

    with pytest.raises(SystemExit) as raised:
        auto_import.run()

    captured = capsys.readouterr()
    assert raised.value.code == 3
    assert "no hay apunte de auditoría" in captured.err
    assert "puede NO haber quedado puesto" in captured.err
    assert auto_import.audit_summaries == []
    assert "detalle-secreto" not in captured.err + captured.out


def test_an_interruption_settling_the_notice_with_a_contradicting_checkpoint_prints_its_remedy(
    auto_import: _AutoImportRun, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from melora.backup import restore_notice_marker

    def interrupted(*args, **kwargs):
        raise KeyboardInterrupt("detalle-secreto")

    monkeypatch.setattr(restore_notice_marker, "raise_restore_notice", interrupted)
    auto_import.checkpoint_left_contradicting = True

    with pytest.raises(SystemExit) as raised:
        auto_import.run()

    err = capsys.readouterr().err
    assert raised.value.code == 3
    assert auto_import.cli._CONTRADICTING_CHECKPOINT_REMEDY in err
    assert "puede NO haber quedado puesto" in err
    assert "detalle-secreto" not in err


@pytest.mark.parametrize("auto_import", [{"records_lost": 3}], indirect=True)
def test_a_refused_automatic_import_leaves_the_notice_untouched(auto_import: _AutoImportRun) -> None:
    from melora.backup.restore_notice_marker import RESTORE_NOTICE_MARKER_NAME, raise_restore_notice

    raise_restore_notice(auto_import.instance, datetime(2026, 11, 1, tzinfo=UTC), None)
    before = (auto_import.instance / RESTORE_NOTICE_MARKER_NAME).read_bytes()

    assert auto_import.run() == 4

    assert (auto_import.instance / RESTORE_NOTICE_MARKER_NAME).read_bytes() == before


@pytest.mark.parametrize("auto_import", [{"records_lost": 3}], indirect=True)
def test_a_refused_automatic_import_records_no_audit_entry(auto_import: _AutoImportRun) -> None:
    assert auto_import.run() == 4

    assert auto_import.audit_summaries == []


def test_a_failure_recording_the_audit_exits_3_and_never_prints_the_exception_text(
    auto_import: _AutoImportRun, capsys: pytest.CaptureFixture[str]
) -> None:
    auto_import.audit_failure = RuntimeError("detalle-secreto-de-postgres")

    code = auto_import.run()

    captured = capsys.readouterr()
    assert code == 3
    assert auto_import.imports == [0]
    assert "no hay apunte de auditoría" in captured.err
    assert "RuntimeError" in captured.err
    assert "detalle-secreto" not in captured.err + captured.out


def test_a_contradicting_checkpoint_left_after_the_automatic_import_exits_3_and_prints_the_remedy(
    auto_import: _AutoImportRun, capsys: pytest.CaptureFixture[str]
) -> None:
    auto_import.checkpoint_left_contradicting = True

    code = auto_import.run()

    captured = capsys.readouterr()
    assert code == 3
    assert len(auto_import.audit_summaries) == 1
    assert auto_import.cli._CONTRADICTING_CHECKPOINT_REMEDY in captured.err


def test_a_contradicting_checkpoint_and_a_failed_audit_exit_3_and_still_print_the_remedy(
    auto_import: _AutoImportRun, capsys: pytest.CaptureFixture[str]
) -> None:
    auto_import.checkpoint_left_contradicting = True
    auto_import.audit_failure = RuntimeError("detalle-secreto-de-postgres")

    code = auto_import.run()

    captured = capsys.readouterr()
    assert code == 3
    assert "no hay apunte de auditoría" in captured.err
    assert auto_import.cli._CONTRADICTING_CHECKPOINT_REMEDY in captured.err
    assert "detalle-secreto" not in captured.err + captured.out


def test_an_interruption_with_a_contradicting_checkpoint_exits_3_and_prints_the_remedy(
    auto_import: _AutoImportRun, capsys: pytest.CaptureFixture[str]
) -> None:
    auto_import.checkpoint_left_contradicting = True
    auto_import.audit_failure = KeyboardInterrupt("detalle-secreto")

    with pytest.raises(SystemExit) as raised:
        auto_import.run()

    assert raised.value.code == 3
    assert auto_import.cli._CONTRADICTING_CHECKPOINT_REMEDY in capsys.readouterr().err


def test_an_interruption_recording_the_audit_exits_3_with_system_exit(
    auto_import: _AutoImportRun, capsys: pytest.CaptureFixture[str]
) -> None:
    auto_import.audit_failure = KeyboardInterrupt("detalle-secreto")

    with pytest.raises(SystemExit) as raised:
        auto_import.run()

    captured = capsys.readouterr()
    assert raised.value.code == 3
    assert "no hay apunte de auditoría" in captured.err
    assert "KeyboardInterrupt" in captured.err
    assert "detalle-secreto" not in captured.err + captured.out


@pytest.mark.parametrize("auto_import", [{"records_lost": 3}], indirect=True)
def test_a_new_instance_with_loss_does_not_import_and_exits_4(
    auto_import: _AutoImportRun, capsys: pytest.CaptureFixture[str]
) -> None:
    code = auto_import.run()

    assert code == 4
    assert auto_import.imports == []
    assert "--accept-journal-loss" in capsys.readouterr().err


@pytest.mark.parametrize("auto_import", [{"is_new": False}], indirect=True)
def test_a_destination_not_proven_new_neither_sets_aside_nor_imports(
    auto_import: _AutoImportRun, capsys: pytest.CaptureFixture[str]
) -> None:
    code = auto_import.run()

    assert code == 0
    assert auto_import.imports == [] and auto_import.validations == 0
    assert auto_import.journal.exists() and auto_import.checkpoint.exists()
    assert auto_import.set_aside_names(auto_import.instance) == []
    assert "journal import-from-backup" in capsys.readouterr().out


def test_a_failed_set_aside_does_not_import_and_says_what_was_already_set_aside(
    auto_import: _AutoImportRun, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    real_replace = Path.replace

    def failing_on_checkpoint(self: Path, target):
        if self.name == auto_import.checkpoint.name:
            raise PermissionError("denegado")
        return real_replace(self, target)

    monkeypatch.setattr(Path, "replace", failing_on_checkpoint)

    code = auto_import.run()

    assert code == 4
    assert auto_import.imports == [] and auto_import.validations == 0
    assert auto_import.checkpoint.exists()
    (journal_aside,) = auto_import.set_aside_names(auto_import.instance)
    assert journal_aside in capsys.readouterr().err


def test_an_unsettled_purge_obligation_keeps_exit_3_and_does_not_import(
    auto_import: _AutoImportRun, capsys: pytest.CaptureFixture[str]
) -> None:
    auto_import.purge_notice = restore.PurgeNoticeStatus.FAILED

    code = auto_import.run()

    assert code == 3
    assert auto_import.imports == [] and auto_import.validations == 0
    assert auto_import.journal.exists() and auto_import.checkpoint.exists()
    assert "NO se ha importado" in capsys.readouterr().err


def test_a_checkpoint_of_the_copy_is_left_in_place_for_the_validation_to_use(auto_import: _AutoImportRun) -> None:
    from melora.platform.security_journal.checkpoint import CheckpointReading, CheckpointState

    auto_import.checkpoint_reading = CheckpointReading(CheckpointState.USABLE, generation=1, sha256="a" * 64)

    code = auto_import.run()

    assert code == 0
    assert auto_import.read_checkpoint_calls == ["x"]
    assert auto_import.checkpoint_present_at_validation is True
    assert auto_import.checkpoint.exists()
    assert auto_import.set_aside_names(auto_import.keyring_dir) == []
    assert not auto_import.journal.exists()
    assert len(auto_import.set_aside_names(auto_import.instance)) == 1


def test_a_checkpoint_of_another_instance_is_set_aside_not_deleted(auto_import: _AutoImportRun) -> None:
    code = auto_import.run()

    assert code == 0
    assert auto_import.checkpoint_present_at_validation is False
    (checkpoint_aside,) = auto_import.set_aside_names(auto_import.keyring_dir)
    assert (auto_import.keyring_dir / checkpoint_aside).read_text(encoding="utf-8") == "checkpoint"


@pytest.mark.parametrize("auto_import", [{"records_lost": 2}], indirect=True)
def test_a_checkpoint_of_the_copy_with_lost_records_exits_4_and_does_not_import(
    auto_import: _AutoImportRun, capsys: pytest.CaptureFixture[str]
) -> None:
    from melora.platform.security_journal.checkpoint import CheckpointReading, CheckpointState

    auto_import.checkpoint_reading = CheckpointReading(CheckpointState.USABLE, generation=9, sha256="b" * 64)

    code = auto_import.run()

    assert code == 4
    assert auto_import.imports == []
    assert auto_import.validations == 1 and auto_import.checkpoint_present_at_validation is True
    assert "ceremonia" in capsys.readouterr().err


def test_an_unverifiable_checkpoint_of_unknown_origin_is_neither_touched_nor_imported(
    auto_import: _AutoImportRun, capsys: pytest.CaptureFixture[str]
) -> None:
    from melora.platform.security_journal.checkpoint import CheckpointReading, CheckpointState, UnverifiableReason

    auto_import.checkpoint_reading = CheckpointReading(
        CheckpointState.UNVERIFIABLE, reason=UnverifiableReason.INVALID_MAC
    )

    code = auto_import.run()

    assert code == 4
    assert auto_import.imports == [] and auto_import.validations == 0
    assert auto_import.checkpoint.exists() and auto_import.journal.exists()
    assert auto_import.set_aside_names(auto_import.keyring_dir) == []
    assert "journal import-from-backup" in capsys.readouterr().err


def test_without_a_master_key_nothing_is_imported_and_no_key_is_generated(
    auto_import: _AutoImportRun, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    auto_import.keyring = None
    monkeypatch.setattr(
        auto_import.cli,
        "_load_keyring_read_only",
        lambda settings: pytest.fail("la importacion no debe generar una clave"),
    )

    code = auto_import.run()

    assert code == 4
    assert auto_import.keyring_loads == 1
    assert auto_import.imports == [] and auto_import.validations == 0
    assert auto_import.journal.exists() and auto_import.checkpoint.exists()
    assert "journal import-from-backup" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("state_name", "expected", "unexpected"),
    [
        ("USABLE", "atestiguada por el punto de control", "NO se ha probado"),
        ("ABSENT", "NO se ha probado", "atestiguada"),
    ],
)
def test_the_freshness_message_follows_the_checkpoint_state(
    auto_import: _AutoImportRun,
    capsys: pytest.CaptureFixture[str],
    state_name: str,
    expected: str,
    unexpected: str,
) -> None:
    from melora.platform.security_journal.checkpoint import CheckpointState

    auto_import.checkpoint_state = CheckpointState[state_name]

    assert auto_import.run() == 0

    out = capsys.readouterr().out
    assert expected in out and unexpected not in out


def _failing_import(error: BaseException, auto_import: _AutoImportRun, write_journal: bool):
    async def failing(settings, keyring, export_file, export_block, acknowledged):
        if write_journal:
            auto_import.journal.write_text("escrito\n", encoding="utf-8")
        raise error

    return failing


@pytest.mark.parametrize(("write_journal", "expected_code"), [(False, 4), (True, 3)])
def test_an_unexpected_error_after_the_restore_never_exits_1(
    auto_import: _AutoImportRun,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    write_journal: bool,
    expected_code: int,
) -> None:
    monkeypatch.setattr(
        auto_import.cli, "_run_journal_import", _failing_import(RuntimeError("secreto"), auto_import, write_journal)
    )

    code = auto_import.run()

    assert code == expected_code
    err = capsys.readouterr().err
    assert "Error inesperado" in err and "RuntimeError" in err and "secreto" not in err
    assert ("NO repitas" in err) is (expected_code == 3)


def test_an_interrupt_after_the_journal_was_written_exits_3(
    auto_import: _AutoImportRun, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(
        auto_import.cli, "_run_journal_import", _failing_import(KeyboardInterrupt(), auto_import, True)
    )

    with pytest.raises(SystemExit) as raised:
        auto_import.run()

    assert raised.value.code == 3
    assert "KeyboardInterrupt" in capsys.readouterr().err


def test_an_interrupt_before_the_journal_was_written_exits_4_and_says_the_database_is_restored(
    auto_import: _AutoImportRun, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(
        auto_import.cli, "_run_journal_import", _failing_import(KeyboardInterrupt(), auto_import, False)
    )

    code = auto_import.run()

    assert code == 4
    err = capsys.readouterr().err
    assert "Interrupción (KeyboardInterrupt)" in err
    assert "La base está restaurada y el diario NO se ha importado" in err
    assert "journal import-from-backup" in err


def test_an_interrupt_before_anything_was_set_aside_exits_4_with_the_hint(
    auto_import: _AutoImportRun, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def interrupted(settings, after_restore=False):
        raise KeyboardInterrupt

    monkeypatch.setattr(auto_import.cli, "_application_services_block", interrupted)

    code = auto_import.run()

    assert code == 4
    assert auto_import.imports == []
    assert auto_import.journal.exists() and auto_import.checkpoint.exists()
    err = capsys.readouterr().err
    assert "la base está restaurada" in err.lower() and "journal import-from-backup" in err
    assert "apártalo" in err


def test_a_system_exit_during_the_automatic_import_keeps_its_code(
    auto_import: _AutoImportRun, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(auto_import.cli, "_run_journal_import", _failing_import(SystemExit(7), auto_import, False))

    with pytest.raises(SystemExit) as raised:
        auto_import.run()

    assert raised.value.code == 7


def test_open_application_connections_after_the_restore_set_nothing_aside_and_exit_4(
    auto_import: _AutoImportRun, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from melora.backup import restore_guard

    calls = 0

    async def connections_appear_after_the_restore(engine, settings):
        nonlocal calls
        calls += 1
        return 0 if calls == 1 else 2

    monkeypatch.setattr(restore_guard, "count_application_connections", connections_appear_after_the_restore)

    code = auto_import.run()

    assert code == 4
    assert auto_import.imports == [] and auto_import.validations == 0
    assert auto_import.journal.exists() and auto_import.checkpoint.exists()
    assert auto_import.set_aside_names(auto_import.instance) == []
    err = capsys.readouterr().err
    assert "conexión(es) abierta(s)" in err
    assert "repite" not in err and "no se ha hecho nada" not in err.lower()


def test_open_connections_before_the_restore_keep_their_repeat_wording(
    auto_import: _AutoImportRun, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from melora.backup import restore_guard

    async def always_connected(engine, settings):
        return 2

    monkeypatch.setattr(restore_guard, "count_application_connections", always_connected)

    code = auto_import.run()

    assert code == 2
    err = capsys.readouterr().err
    assert "y repite; no se ha hecho nada." in err


def test_a_permission_error_loading_the_key_after_the_restore_exits_4(
    auto_import: _AutoImportRun, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from melora.platform import keyring as keyring_module

    def denied(keyring_settings):
        raise PermissionError("ruta-secreta")

    monkeypatch.setattr(keyring_module, "load_keyring_if_present", denied)

    code = auto_import.run()

    assert code == 4
    err = capsys.readouterr().err
    assert "PermissionError" in err and "ruta-secreta" not in err
    assert "NO repitas" not in err
    assert "no lo borres" in err
    assert auto_import.imports == []


def test_a_non_os_error_after_moving_the_journal_aside_names_it_and_does_not_say_repeat(
    auto_import: _AutoImportRun, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from melora.platform import safe_read

    real_presence = safe_read.path_presence

    def breaking_for_the_checkpoint(path: Path) -> bool | None:
        if path.name == auto_import.checkpoint.name:
            raise RuntimeError("secreto")
        return real_presence(path)

    monkeypatch.setattr(safe_read, "path_presence", breaking_for_the_checkpoint)

    code = auto_import.run()

    assert code == 4
    err = capsys.readouterr().err
    (journal_aside,) = auto_import.set_aside_names(auto_import.instance)
    assert "RuntimeError" in err and "secreto" not in err
    assert journal_aside in err
    # Ya apartado: no se pide apartarlo otra vez.
    assert "no lo borres" not in err
    assert "NO repitas" not in err


def test_a_non_os_error_counting_connections_after_the_restore_exits_4(
    auto_import: _AutoImportRun, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from melora.backup import restore_guard

    calls = 0

    async def breaks_after_the_restore(engine, settings):
        nonlocal calls
        calls += 1
        if calls == 1:
            return 0
        raise RuntimeError("secreto")

    monkeypatch.setattr(restore_guard, "count_application_connections", breaks_after_the_restore)

    code = auto_import.run()

    assert code == 4
    err = capsys.readouterr().err
    assert "RuntimeError" in err and "secreto" not in err
    assert "NO repitas" not in err
    assert auto_import.imports == []


def test_a_failed_count_after_the_restore_says_nothing_was_set_aside_only_once(
    auto_import: _AutoImportRun, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from melora.backup import restore_guard

    calls = 0

    async def breaks_after_the_restore(engine, settings):
        nonlocal calls
        calls += 1
        if calls == 1:
            return 0
        raise OSError("secreto")

    monkeypatch.setattr(restore_guard, "count_application_connections", breaks_after_the_restore)

    code = auto_import.run()

    assert code == 4
    err = capsys.readouterr().err
    assert "OSError" in err and "secreto" not in err
    assert err.lower().count("no se ha apartado ni importado nada del diario") == 1


def test_a_failed_restore_of_the_checkpoint_exits_3_with_the_pending_note_and_without_the_hint_of_4(
    auto_import: _AutoImportRun, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from melora.platform.security_journal.journal_import import JournalImportRestoreFailed

    monkeypatch.setattr(
        auto_import.cli,
        "_run_journal_import",
        _failing_import(JournalImportRestoreFailed("no se devolvio"), auto_import, False),
    )
    monkeypatch.setattr(auto_import.cli, "_restore_pending_note", lambda settings, **kwargs: "NOTA PENDIENTE")

    code = auto_import.run()

    assert code == 3
    err = capsys.readouterr().err
    assert "no se devolvio" in err and "NOTA PENDIENTE" in err
    assert "--accept-journal-loss" not in err


def test_an_unreadable_checkpoint_after_the_journal_was_set_aside_still_names_the_set_aside_journal(
    auto_import: _AutoImportRun, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from melora.platform import safe_read

    real_presence = safe_read.path_presence

    def unknown_for_the_checkpoint(path: Path) -> bool | None:
        return None if path.name == auto_import.checkpoint.name else real_presence(path)

    monkeypatch.setattr(safe_read, "path_presence", unknown_for_the_checkpoint)

    code = auto_import.run()

    assert code == 4
    assert auto_import.imports == [] and auto_import.validations == 0
    assert auto_import.checkpoint.exists()
    (journal_aside,) = auto_import.set_aside_names(auto_import.instance)
    assert journal_aside in capsys.readouterr().err


def test_a_destination_with_the_same_instance_id_does_not_suggest_importing_the_journal(
    auto_import: _AutoImportRun, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from melora.backup.new_instance import NotNewInstanceReason
    from melora.backup.new_instance_assessment import NewInstanceAssessment

    verdict = SimpleNamespace(
        is_new_instance=False, reasons=[NotNewInstanceReason.SAME_INSTANCE_ID], newer_backup_marks=()
    )
    monkeypatch.setattr(
        auto_import.cli, "_assess_restore_destination", lambda *a, **k: NewInstanceAssessment(verdict, None)
    )

    code = auto_import.run()

    assert code == 0
    out = capsys.readouterr().out
    assert "--accept-journal-loss" not in out
    assert "mismo identificador de instancia" in out


@pytest.mark.parametrize("auto_import", [{"is_new": False}], indirect=True)
def test_the_hint_for_a_destination_not_proven_new_says_the_destination_journal_must_be_absent(
    auto_import: _AutoImportRun, capsys: pytest.CaptureFixture[str]
) -> None:
    assert auto_import.run() == 0

    out = capsys.readouterr().out
    assert "--accept-journal-loss" in out and "ausente" in out
