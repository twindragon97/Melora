"""Pruebas unitarias de la marca de intento de copia y de la decision de estado (`m25-p7-plan.md` §4 quater)."""

from __future__ import annotations

import os
import stat
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from melora.backup import failure_mark
from melora.backup.failure_mark import (
    ATTEMPT_MARK_NAME,
    AttemptMarkIOError,
    AttemptMarkNameOccupiedError,
    BackupHealthState,
    GarbageAttemptMarkError,
    UnreadableAttemptMarkError,
    decide_backup_health,
    read_attempt_mark,
    read_backup_health,
    write_attempt_mark,
)
from melora.backup.database_dump import TIMESTAMP_FORMAT
from melora.backup.retention import FUTURE_CLOCK_SLACK, MANIFEST_NAME_TOLERANCE, BackupRootMissingError
from melora.platform.safe_read import NotARegularFileError
from tests.unit.test_backup_retention import _make_backup

NOW = datetime(2026, 11, 23, 12, 0, 0, tzinfo=UTC)
MARK = NOW - timedelta(minutes=10)


def _decide(**overrides: object) -> BackupHealthState:
    arguments: dict[str, object] = {
        "configured": True,
        "mark": MARK,
        "mark_unreadable": False,
        "lock_held": False,
        "latest_good_at": None,
        "now": NOW,
    }
    arguments.update(overrides)
    return decide_backup_health(**arguments)  # type: ignore[arg-type]


def test_enum_has_exactly_the_seven_contract_states() -> None:
    assert {state.value for state in BackupHealthState} == {
        "not_configured",
        "never_run",
        "in_progress",
        "failed",
        "ok",
        "mark_unreadable",
        "mark_in_future",
    }


class TestDecide:
    def test_not_configured_wins_over_everything(self) -> None:
        assert _decide(configured=False, mark_unreadable=True, lock_held=True) is BackupHealthState.not_configured

    def test_no_mark_no_good_is_never_run(self) -> None:
        assert _decide(mark=None) is BackupHealthState.never_run

    def test_good_backup_without_mark_is_ok(self) -> None:
        assert _decide(mark=None, latest_good_at=NOW - timedelta(days=3)) is BackupHealthState.ok

    def test_unreadable_mark_is_never_ok(self) -> None:
        state = _decide(mark=None, mark_unreadable=True, latest_good_at=NOW - timedelta(days=1))
        assert state is BackupHealthState.mark_unreadable

    def test_mark_without_good_and_free_lock_is_failed(self) -> None:
        assert _decide() is BackupHealthState.failed

    def test_mark_without_good_and_lock_held_is_in_progress(self) -> None:
        assert _decide(lock_held=True) is BackupHealthState.in_progress

    def test_old_good_backup_before_mark_is_still_failed(self) -> None:
        assert _decide(latest_good_at=MARK - timedelta(days=1)) is BackupHealthState.failed

    def test_good_backup_after_mark_is_ok(self) -> None:
        assert _decide(latest_good_at=MARK + timedelta(seconds=30)) is BackupHealthState.ok

    def test_tolerance_boundary_is_inclusive(self) -> None:
        assert _decide(latest_good_at=MARK - MANIFEST_NAME_TOLERANCE) is BackupHealthState.ok

    def test_just_beyond_tolerance_is_failed(self) -> None:
        beyond = MARK - MANIFEST_NAME_TOLERANCE - timedelta(microseconds=1)
        assert _decide(latest_good_at=beyond) is BackupHealthState.failed

    def test_resolved_mark_is_ok_even_if_lock_held(self) -> None:
        assert _decide(latest_good_at=MARK + timedelta(seconds=5), lock_held=True) is BackupHealthState.ok

    def test_mark_beyond_slack_is_in_future(self) -> None:
        future = NOW + FUTURE_CLOCK_SLACK + timedelta(seconds=1)
        assert _decide(mark=future, latest_good_at=NOW) is BackupHealthState.mark_in_future

    def test_mark_within_slack_is_not_in_future(self) -> None:
        near = NOW + FUTURE_CLOCK_SLACK
        assert _decide(mark=near, latest_good_at=near) is BackupHealthState.ok


class TestMarkIo:
    def test_missing_mark_reads_as_none(self, tmp_path: Path) -> None:
        assert read_attempt_mark(tmp_path) is None

    def test_roundtrip_is_aware_utc(self, tmp_path: Path) -> None:
        moment = datetime(2026, 11, 23, 9, 30, 15, 123456, tzinfo=UTC)
        write_attempt_mark(tmp_path, now=moment)
        read = read_attempt_mark(tmp_path)
        assert read == moment
        assert read is not None and read.utcoffset() == timedelta(0)

    def test_write_overwrites_previous_mark(self, tmp_path: Path) -> None:
        write_attempt_mark(tmp_path, now=NOW - timedelta(days=1))
        write_attempt_mark(tmp_path, now=NOW)
        assert read_attempt_mark(tmp_path) == NOW

    def test_write_rejects_naive_datetime(self, tmp_path: Path) -> None:
        with pytest.raises(ValueError):
            write_attempt_mark(tmp_path, now=datetime(2026, 1, 1))
        assert not (tmp_path / ATTEMPT_MARK_NAME).exists()

    @pytest.mark.skipif(os.name == "nt", reason="los bits de modo POSIX no se aplican en Windows")
    def test_mark_mode_is_0600(self, tmp_path: Path) -> None:
        write_attempt_mark(tmp_path, now=NOW)
        assert stat.S_IMODE((tmp_path / ATTEMPT_MARK_NAME).stat().st_mode) == 0o600

    def test_no_temporary_left_behind(self, tmp_path: Path) -> None:
        write_attempt_mark(tmp_path, now=NOW)
        assert [entry.name for entry in tmp_path.iterdir()] == [ATTEMPT_MARK_NAME]

    def test_failed_replace_keeps_previous_mark_and_propagates(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        write_attempt_mark(tmp_path, now=NOW - timedelta(days=1))

        def failing_replace(source: object, destination: object) -> None:
            raise PermissionError("bloqueado")

        monkeypatch.setattr(failure_mark.os, "replace", failing_replace)
        with pytest.raises(PermissionError):
            write_attempt_mark(tmp_path, now=NOW)
        monkeypatch.undo()
        assert read_attempt_mark(tmp_path) == NOW - timedelta(days=1)
        assert [entry.name for entry in tmp_path.iterdir()] == [ATTEMPT_MARK_NAME]

    def test_garbage_is_unreadable(self, tmp_path: Path) -> None:
        (tmp_path / ATTEMPT_MARK_NAME).write_text("no es una fecha\n")
        with pytest.raises(UnreadableAttemptMarkError):
            read_attempt_mark(tmp_path)

    def test_invalid_utf8_is_unreadable(self, tmp_path: Path) -> None:
        (tmp_path / ATTEMPT_MARK_NAME).write_bytes(b"\xff\xfe\x00")
        with pytest.raises(UnreadableAttemptMarkError):
            read_attempt_mark(tmp_path)

    def test_naive_timestamp_is_unreadable(self, tmp_path: Path) -> None:
        (tmp_path / ATTEMPT_MARK_NAME).write_text("2026-11-23T09:00:00\n")
        with pytest.raises(UnreadableAttemptMarkError):
            read_attempt_mark(tmp_path)

    def test_empty_file_is_unreadable(self, tmp_path: Path) -> None:
        (tmp_path / ATTEMPT_MARK_NAME).write_text("")
        with pytest.raises(UnreadableAttemptMarkError):
            read_attempt_mark(tmp_path)

    def test_directory_in_place_of_mark_is_unreadable(self, tmp_path: Path) -> None:
        (tmp_path / ATTEMPT_MARK_NAME).mkdir()
        with pytest.raises(UnreadableAttemptMarkError):
            read_attempt_mark(tmp_path)


class TestExtremeDates:
    """Las fechas del ano 1 y del 9999 revientan la aritmetica con `timedelta` (`OverflowError`)."""

    YEAR_ONE = datetime(1, 1, 1, tzinfo=UTC)
    YEAR_9999 = datetime(9999, 12, 31, 23, 59, 59, tzinfo=UTC)

    def test_year_one_mark_does_not_overflow(self) -> None:
        assert _decide(mark=self.YEAR_ONE) is BackupHealthState.failed
        assert _decide(mark=self.YEAR_ONE, latest_good_at=NOW) is BackupHealthState.ok

    def test_year_9999_mark_is_in_future(self) -> None:
        assert _decide(mark=self.YEAR_9999, latest_good_at=NOW) is BackupHealthState.mark_in_future

    def test_year_9999_now_does_not_overflow(self) -> None:
        assert _decide(now=self.YEAR_9999, mark=self.YEAR_9999) is BackupHealthState.failed

    def test_year_9999_good_backup_does_not_overflow(self) -> None:
        assert _decide(latest_good_at=self.YEAR_9999) is BackupHealthState.ok

    def test_out_of_range_offset_is_unreadable(self, tmp_path: Path) -> None:
        (tmp_path / ATTEMPT_MARK_NAME).write_text("0001-01-01T00:00:00+05:00\n")
        with pytest.raises(UnreadableAttemptMarkError):
            read_attempt_mark(tmp_path)

    def test_conversion_overflow_is_unreadable_even_if_parse_succeeds(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """`astimezone` fuera del `try` se escapaba como `OverflowError`; esto lo fija en cualquier version de Python."""

        class Overflowing(datetime):
            def astimezone(self, tz: object = None) -> datetime:  # type: ignore[override]
                raise OverflowError("fuera de rango")

        monkeypatch.setattr(
            failure_mark,
            "datetime",
            type("D", (), {"fromisoformat": staticmethod(lambda text: Overflowing(2026, 1, 1, tzinfo=UTC))}),
        )
        (tmp_path / ATTEMPT_MARK_NAME).write_text("2026-01-01T00:00:00+00:00\n")
        with pytest.raises(UnreadableAttemptMarkError):
            read_attempt_mark(tmp_path)


class TestHardenedRead:
    def test_oversized_mark_is_unreadable(self, tmp_path: Path) -> None:
        (tmp_path / ATTEMPT_MARK_NAME).write_bytes(b"2" * 257)
        with pytest.raises(UnreadableAttemptMarkError):
            read_attempt_mark(tmp_path)

    def test_mark_at_limit_is_read(self, tmp_path: Path) -> None:
        (tmp_path / ATTEMPT_MARK_NAME).write_bytes(b"2026-11-23T09:00:00+00:00" + b" " * (256 - 25))
        assert read_attempt_mark(tmp_path) == datetime(2026, 11, 23, 9, 0, tzinfo=UTC)

    def test_descriptor_is_closed_when_fdopen_fails(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        (tmp_path / ATTEMPT_MARK_NAME).write_text("2026-11-23T09:00:00+00:00\n")
        real_open = os.open
        descriptors: list[int] = []

        def spy(path: object, *args: object, **kwargs: object) -> int:
            descriptor = real_open(path, *args, **kwargs)
            if Path(str(path)).name == ATTEMPT_MARK_NAME:
                descriptors.append(descriptor)
            return descriptor

        def refuse_fdopen(*_args: object, **_kwargs: object) -> None:
            raise IsADirectoryError("ahora es un directorio")

        monkeypatch.setattr(failure_mark.os, "open", spy)
        monkeypatch.setattr(failure_mark.os, "fdopen", refuse_fdopen)

        with pytest.raises(UnreadableAttemptMarkError):
            read_attempt_mark(tmp_path)

        assert len(descriptors) == 1
        with pytest.raises(OSError):
            os.fstat(descriptors[0])  # cerrado: si sigue abierto, el descriptor se filtro

    @pytest.mark.skipif(os.name == "nt", reason="los enlaces simbolicos exigen privilegios en Windows")
    def test_symlink_is_unreadable(self, tmp_path: Path) -> None:
        target = tmp_path / "otro"
        target.write_text("2026-11-23T09:00:00+00:00\n")
        (tmp_path / ATTEMPT_MARK_NAME).symlink_to(target)
        # La subclase, no la base: un enlace es basura que una pulsacion cura, no un nombre ocupado.
        with pytest.raises(GarbageAttemptMarkError) as raised:
            read_attempt_mark(tmp_path)
        assert not isinstance(raised.value, AttemptMarkNameOccupiedError)

    @pytest.mark.skipif(os.name == "nt", reason="los enlaces simbolicos exigen privilegios en Windows")
    def test_symlink_is_cured_by_a_write(self, tmp_path: Path) -> None:
        """`rename()` sustituye el enlace mismo (no su destino): por eso es basura curable y no un nombre ocupado.

        Nota de plataforma, CORREGIDA tras medirla en Windows (la version anterior decia «un enlace o junction» y la
        mitad del junction era falsa): un *junction* a un directorio da `S_ISDIR` en `lstat`, asi que se clasifica
        como NOMBRE OCUPADO y se trata bien. El hueco de Windows es solo el **enlace simbolico** a un directorio:
        `lstat` dice enlace, se clasifica como basura, pero `MoveFileEx` no puede sustituirlo, asi que cada pulsacion
        acabaria en 503. En Linux `rename()` si sustituye un enlace, el despliegue no esta afectado, y en POSIX el
        directorio es el unico no-fichero-corriente que `os.replace` no puede sustituir: la frontera esta acotada."""
        target = tmp_path / "otro"
        target.write_text("destino intacto\n")
        (tmp_path / ATTEMPT_MARK_NAME).symlink_to(target)
        write_attempt_mark(tmp_path, now=NOW)
        assert read_attempt_mark(tmp_path) == NOW
        assert not (tmp_path / ATTEMPT_MARK_NAME).is_symlink()
        assert target.read_text() == "destino intacto\n"

    @pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="las FIFO solo existen en POSIX")
    def test_fifo_is_cured_by_a_write(self, tmp_path: Path) -> None:
        os.mkfifo(tmp_path / ATTEMPT_MARK_NAME)
        write_attempt_mark(tmp_path, now=NOW)
        assert read_attempt_mark(tmp_path) == NOW

    @pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="las FIFO solo existen en POSIX")
    def test_fifo_is_unreadable_and_does_not_block(self, tmp_path: Path) -> None:
        """Si el codigo vuelve a ser vulnerable el `open()` se cuelga: la alarma lo convierte en rojo."""
        import signal

        def timed_out(signum: int, frame: object) -> None:
            raise AssertionError("read_attempt_mark se colgo con una FIFO")

        os.mkfifo(tmp_path / ATTEMPT_MARK_NAME)
        previous = signal.signal(signal.SIGALRM, timed_out)
        signal.alarm(5)
        try:
            with pytest.raises(GarbageAttemptMarkError) as raised:
                read_attempt_mark(tmp_path)
            assert not isinstance(raised.value, AttemptMarkNameOccupiedError)
        finally:
            signal.alarm(0)
            signal.signal(signal.SIGALRM, previous)


class TestClassificationByMode:
    """La DECISION del clasificador ante un modo dado, sin tocar el sistema de ficheros: corre en toda plataforma.

    Conviven con las pruebas reales de arriba (`test_symlink_*`, `test_fifo_*`), que se saltan en Windows pero prueban
    el sistema de ficheros de verdad en Linux. Estas prueban la LOGICA en todas partes, incluida la maquina donde se
    mide antes de entregar. No borres unas por tener las otras. Falsean `read_regular_file_capped` (rechaza) y
    `os.lstat` (devuelve el modo)."""

    @staticmethod
    def _plant_mode(mode: int, monkeypatch: pytest.MonkeyPatch) -> None:
        def refuse(*_args: object, **_kwargs: object) -> bytes:
            raise NotARegularFileError("no es un fichero corriente")

        monkeypatch.setattr(failure_mark, "read_regular_file_capped", refuse)
        monkeypatch.setattr(failure_mark.os, "lstat", lambda _path: os.stat_result((mode, 0, 0, 1, 0, 0, 0, 0, 0, 0)))

    @pytest.mark.parametrize("mode", [stat.S_IFLNK, stat.S_IFIFO, stat.S_IFSOCK, stat.S_IFBLK, stat.S_IFCHR])
    def test_non_directory_non_regular_is_curable_garbage(
        self, mode: int, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        self._plant_mode(mode, monkeypatch)
        with pytest.raises(GarbageAttemptMarkError) as raised:
            read_attempt_mark(tmp_path)
        assert not isinstance(raised.value, AttemptMarkNameOccupiedError)

    def test_directory_is_name_occupied(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self._plant_mode(stat.S_IFDIR, monkeypatch)
        with pytest.raises(AttemptMarkNameOccupiedError) as raised:
            read_attempt_mark(tmp_path)
        assert not isinstance(raised.value, GarbageAttemptMarkError)


def _plant_cause(cause: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    mark = tmp_path / ATTEMPT_MARK_NAME
    if cause == "directory":
        mark.mkdir()
    elif cause == "too_big":
        mark.write_bytes(b"2" * 257)
    elif cause == "naive":
        mark.write_text("2026-11-23T09:00:00\n")
    elif cause == "not_a_date":
        mark.write_text("no es una fecha\n")
    else:
        mark.write_text("2026-11-23T09:00:00+00:00\n")

        def failing_read(*_args: object, **_kwargs: object) -> bytes:
            raise PermissionError("volumen ilegible")

        monkeypatch.setattr(failure_mark, "read_regular_file_capped", failing_read)


GARBAGE_CAUSES = ["too_big", "naive", "not_a_date"]
ALL_CAUSES = [*GARBAGE_CAUSES, "directory", "io_error"]


class TestCauseClasses:
    """Tres causas son contenido basura (las cura una pasada), un directorio ocupa el nombre y una es E/S (las dos
    ultimas las cura el operador)."""

    def test_directory_is_name_occupied_and_not_garbage(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        _plant_cause("directory", tmp_path, monkeypatch)
        with pytest.raises(AttemptMarkNameOccupiedError) as raised:
            read_attempt_mark(tmp_path)
        assert not isinstance(raised.value, GarbageAttemptMarkError)

    def test_directory_defeats_the_write_whatever_the_oserror_class(self, tmp_path: Path) -> None:
        """Por que no es basura curable: ninguna pasada puede sobrescribirlo (sin atar la clase de la excepcion, que
        cambia entre plataformas)."""
        (tmp_path / ATTEMPT_MARK_NAME).mkdir()
        with pytest.raises(OSError):
            write_attempt_mark(tmp_path, now=NOW)

    @pytest.mark.parametrize("cause", GARBAGE_CAUSES)
    def test_garbage_is_cured_by_a_write(self, cause: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        _plant_cause(cause, tmp_path, monkeypatch)
        write_attempt_mark(tmp_path, now=NOW)
        assert read_attempt_mark(tmp_path) == NOW

    @pytest.mark.parametrize("cause", GARBAGE_CAUSES)
    def test_garbage_content_raises_the_garbage_class(
        self, cause: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _plant_cause(cause, tmp_path, monkeypatch)
        with pytest.raises(GarbageAttemptMarkError):
            read_attempt_mark(tmp_path)

    def test_io_failure_raises_the_io_class_and_not_the_garbage_one(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _plant_cause("io_error", tmp_path, monkeypatch)
        with pytest.raises(AttemptMarkIOError) as raised:
            read_attempt_mark(tmp_path)
        assert not isinstance(raised.value, GarbageAttemptMarkError)
        assert isinstance(raised.value.__cause__, PermissionError)

    @pytest.mark.parametrize("cause", ALL_CAUSES)
    def test_both_classes_are_caught_as_the_base(
        self, cause: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _plant_cause(cause, tmp_path, monkeypatch)
        with pytest.raises(UnreadableAttemptMarkError):
            read_attempt_mark(tmp_path)

    @pytest.mark.parametrize("cause", ALL_CAUSES)
    def test_health_stays_mark_unreadable_for_all_five_causes(
        self, cause: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _plant_cause(cause, tmp_path, monkeypatch)
        monkeypatch.setattr(failure_mark, "latest_good_backup", lambda *a, **k: None)
        state = read_backup_health(tmp_path, tmp_path, configured=True, lock_held=False, now=NOW)
        assert state is BackupHealthState.mark_unreadable


class TestReadBackupHealth:
    def test_not_configured_does_not_touch_disk(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        def boom(*args: object, **kwargs: object) -> None:
            raise AssertionError("no debe leer disco")

        monkeypatch.setattr(failure_mark, "latest_good_backup", boom)
        state = read_backup_health(tmp_path, tmp_path, configured=False, lock_held=False, now=NOW)
        assert state is BackupHealthState.not_configured

    def test_unreadable_mark_becomes_state(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(failure_mark, "latest_good_backup", lambda *a, **k: None)
        (tmp_path / ATTEMPT_MARK_NAME).write_text("basura")
        state = read_backup_health(tmp_path, tmp_path, configured=True, lock_held=False, now=NOW)
        assert state is BackupHealthState.mark_unreadable

    def test_mark_and_no_good_backup_is_failed(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(failure_mark, "latest_good_backup", lambda *a, **k: None)
        write_attempt_mark(tmp_path, now=MARK)
        failed = read_backup_health(tmp_path, tmp_path, configured=True, lock_held=False, now=NOW)
        in_progress = read_backup_health(tmp_path, tmp_path, configured=True, lock_held=True, now=NOW)
        assert failed is BackupHealthState.failed
        assert in_progress is BackupHealthState.in_progress

    def test_good_backup_name_resolves_mark(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        good = tmp_path / (MARK + timedelta(seconds=40)).strftime(TIMESTAMP_FORMAT)
        monkeypatch.setattr(failure_mark, "latest_good_backup", lambda *a, **k: good)
        write_attempt_mark(tmp_path, now=MARK)
        state = read_backup_health(tmp_path, tmp_path, configured=True, lock_held=False, now=NOW)
        assert state is BackupHealthState.ok

    def test_mark_in_instance_volume_and_good_backups_in_backup_root_is_ok(self, tmp_path: Path) -> None:
        """Sin dobles: la marca vive en el volumen de instancia y las copias en `<root>/<instance_id>`. Con un solo
        directorio esto no se podia expresar, y `read_backup_health` nunca veia ninguna copia buena."""
        instance_volume = tmp_path / "instance"
        instance_volume.mkdir()
        backups = tmp_path / "backups" / "melora-instance"
        backups.mkdir(parents=True)
        write_attempt_mark(instance_volume, now=MARK)
        _make_backup(backups, (MARK + timedelta(seconds=40)).strftime(TIMESTAMP_FORMAT))

        state = read_backup_health(instance_volume, backups, configured=True, lock_held=False, now=NOW)

        assert state is BackupHealthState.ok

    def test_new_install_without_backups_directory_is_never_run(self, tmp_path: Path) -> None:
        """Instalacion nueva: la raiz existe y `<backup_dir>/<instance_id>` todavia no. Sin dobles, escaneo real."""
        (tmp_path / "backups").mkdir()
        missing = tmp_path / "backups" / "melora-instance"

        state = read_backup_health(tmp_path, missing, configured=True, lock_held=False, now=NOW)

        assert state is BackupHealthState.never_run

    def test_missing_backup_root_is_a_failure_not_a_new_install(self, tmp_path: Path) -> None:
        """Volumen de copias sin montar: falta la RAIZ, y eso no puede leerse como `never_run`."""
        missing = tmp_path / "backups" / "melora-instance"

        with pytest.raises(BackupRootMissingError):
            read_backup_health(tmp_path, missing, configured=True, lock_held=False, now=NOW)

    def test_new_install_with_mark_and_no_directory_is_failed(self, tmp_path: Path) -> None:
        write_attempt_mark(tmp_path, now=MARK)
        (tmp_path / "backups").mkdir()
        missing = tmp_path / "backups" / "melora-instance"

        state = read_backup_health(tmp_path, missing, configured=True, lock_held=False, now=NOW)

        assert state is BackupHealthState.failed

    def test_unreadable_backups_directory_is_not_no_backups(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Un directorio que existe y no se puede leer NO es «no hay copias»: tiene que salir el fallo. El `EACCES`
        real no se reproduce en Windows, asi que se SIMULA haciendo que el escaneo lance `PermissionError`; lo que
        se comprueba es que solo `FileNotFoundError` se absorbe (con `except OSError` esta prueba se pone roja)."""

        def denied(*_args: object, **_kwargs: object) -> None:
            raise PermissionError(13, "Permission denied")

        monkeypatch.setattr(failure_mark, "latest_good_backup", denied)

        with pytest.raises(PermissionError):
            read_backup_health(tmp_path, tmp_path, configured=True, lock_held=False, now=NOW)
