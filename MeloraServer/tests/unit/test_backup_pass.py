"""La pasada de copia bajo la clave 15 (`try_hold_backup_pass_lock` y `run_backup_pass`), sin base real."""

from __future__ import annotations

import asyncio
import os
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from melora.backup.backup_pass import BackupPassStatus, run_backup_pass
from melora.backup.restore_plan import RESTORE_MARKER_NAME
from melora.data.advisory_lock import BACKUP_PASS_LOCK_CLASSID, try_hold_backup_pass_lock


class _FakeResult:
    def __init__(self, value: bool) -> None:
        self._value = value

    def scalar_one(self) -> bool:
        return self._value


class _FakeConnection:
    def __init__(self, *, acquired: bool, unlock_fails: bool = False) -> None:
        self._acquired = acquired
        self._unlock_fails = unlock_fails
        self.statements: list[str] = []
        self.params: list[Any] = []
        self.options: dict[str, Any] = {}
        self.invalidated = False

    async def execution_options(self, **options: Any) -> "_FakeConnection":
        self.options.update(options)
        return self

    async def execute(self, statement: Any, params: Any = None) -> _FakeResult:
        sql = str(statement)
        self.statements.append(sql)
        self.params.append(params)
        if "pg_advisory_unlock" in sql and self._unlock_fails:
            raise RuntimeError("conexion rota")
        return _FakeResult(self._acquired)

    async def invalidate(self) -> None:
        self.invalidated = True

    async def __aenter__(self) -> "_FakeConnection":
        return self

    async def __aexit__(self, *_exc: object) -> None:
        return None


class _FakeEngine:
    def __init__(self, connection: _FakeConnection) -> None:
        self._connection = connection

    def connect(self) -> _FakeConnection:
        return self._connection


class _Backup:
    """Doble de `create_database_backup`: cuenta llamadas y puede fallar."""

    def __init__(self, *, error: BaseException | None = None) -> None:
        self.calls = 0
        self._error = error
        self.result = SimpleNamespace(directory=Path("raiz") / "instancia" / "copia-nueva")

    async def __call__(self, settings: object, keyring: object, **_options: Any) -> Any:
        self.calls += 1
        if self._error is not None:
            raise self._error
        return self.result


async def _run(
    connection: _FakeConnection,
    backup: _Backup,
    instance_directory: Path,
    **options: Any,
) -> Any:
    options.setdefault("purge", lambda _directory: None)
    options.setdefault("sweep", lambda _directory, **_kwargs: None)
    options.setdefault("write_mark", lambda _directory: None)
    return await run_backup_pass(
        _FakeEngine(connection),  # type: ignore[arg-type]
        object(),  # type: ignore[arg-type]
        object(),  # type: ignore[arg-type]
        create_backup=backup,
        instance_directory=instance_directory,
        **options,
    )


async def test_the_lock_is_session_level_in_autocommit_with_key_15() -> None:
    connection = _FakeConnection(acquired=True)
    async with try_hold_backup_pass_lock(_FakeEngine(connection)) as held:  # type: ignore[arg-type]
        assert held is connection
    assert "pg_try_advisory_lock" in connection.statements[0]
    assert "xact" not in connection.statements[0]
    assert connection.params[0]["classid"] == BACKUP_PASS_LOCK_CLASSID == 15
    assert connection.options == {"isolation_level": "AUTOCOMMIT"}
    assert "pg_advisory_unlock" in connection.statements[-1]


async def test_busy_lock_skips_the_backup_and_says_so(tmp_path: Path) -> None:
    connection = _FakeConnection(acquired=False)
    backup = _Backup()
    outcome = await _run(connection, backup, tmp_path)
    assert outcome.status is BackupPassStatus.SKIPPED_LOCK_BUSY
    assert backup.calls == 0
    assert outcome.backup is None and outcome.error is None
    assert not any("pg_advisory_unlock" in sql for sql in connection.statements)


async def test_free_lock_runs_the_backup_once_and_releases(tmp_path: Path) -> None:
    connection = _FakeConnection(acquired=True)
    backup = _Backup()
    outcome = await _run(connection, backup, tmp_path)
    assert outcome.status is BackupPassStatus.DONE
    assert outcome.backup is backup.result
    assert backup.calls == 1
    assert "pg_advisory_unlock" in connection.statements[-1]


async def test_a_failing_backup_is_a_value_and_releases_the_lock(tmp_path: Path) -> None:
    connection = _FakeConnection(acquired=True)
    boom = OSError("disco lleno")
    outcome = await _run(connection, _Backup(error=boom), tmp_path)
    assert outcome.status is BackupPassStatus.FAILED
    assert outcome.error is boom
    assert any("pg_advisory_unlock" in sql for sql in connection.statements)
    assert connection.invalidated is False


async def test_a_failing_unlock_invalidates_the_connection(tmp_path: Path) -> None:
    connection = _FakeConnection(acquired=True, unlock_fails=True)
    outcome = await _run(connection, _Backup(), tmp_path)
    assert outcome.status is BackupPassStatus.DONE
    assert connection.invalidated is True


async def test_cancellation_propagates_and_releases_the_lock(tmp_path: Path) -> None:
    connection = _FakeConnection(acquired=True)
    with pytest.raises(asyncio.CancelledError):
        await _run(connection, _Backup(error=asyncio.CancelledError()), tmp_path)
    assert any("pg_advisory_unlock" in sql for sql in connection.statements)


async def test_restore_pending_refuses_the_backup_and_touches_nothing(tmp_path: Path) -> None:
    (tmp_path / RESTORE_MARKER_NAME).write_text("x")
    backup = _Backup()
    events: list[str] = []
    outcome = await _run(
        _FakeConnection(acquired=True),
        backup,
        tmp_path,
        sweep=lambda _d, **_k: events.append("sweep"),
        write_mark=lambda _d: events.append("mark"),
    )
    assert outcome.status is BackupPassStatus.SKIPPED_RESTORE_PENDING
    assert backup.calls == 0 and events == []


async def test_a_dangling_restore_marker_symlink_still_refuses(tmp_path: Path) -> None:
    try:
        (tmp_path / RESTORE_MARKER_NAME).symlink_to(tmp_path / "no-existe")
    except OSError:
        pytest.skip("sin permiso para crear enlaces simbolicos")
    backup = _Backup()
    outcome = await _run(_FakeConnection(acquired=True), backup, tmp_path)
    assert outcome.status is BackupPassStatus.SKIPPED_RESTORE_PENDING
    assert backup.calls == 0


async def test_an_undeterminable_restore_marker_refuses_the_backup_and_logs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    # El EACCES real no se reproduce en este Windows: se simula haciendo que `lstat` falle solo para el marcador.
    # En Linux (produccion) `os.path.lexists` pasaria por ese `lstat` y devolveria False: la prueba se pondria roja.
    real_lstat = os.lstat

    def lstat_refusing_the_marker(path: Any, *args: Any, **kwargs: Any) -> Any:
        if Path(path).name == RESTORE_MARKER_NAME:
            raise PermissionError(13, "denegado")
        return real_lstat(path, *args, **kwargs)

    monkeypatch.setattr(os, "lstat", lstat_refusing_the_marker)
    backup = _Backup()
    events: list[str] = []
    with caplog.at_level("ERROR"):
        outcome = await _run(
            _FakeConnection(acquired=True),
            backup,
            tmp_path,
            sweep=lambda _d, **_k: events.append("sweep"),
            write_mark=lambda _d: events.append("mark"),
        )
    # No saber no es «hay restauracion»: estado propio, y la pasada sigue sin copiar.
    assert outcome.status is BackupPassStatus.SKIPPED_RESTORE_UNVERIFIABLE
    assert outcome.status is not BackupPassStatus.SKIPPED_RESTORE_PENDING
    assert backup.calls == 0 and events == []
    assert "No se pudo comprobar `restore-pending`" in caplog.text
    assert str(tmp_path) not in caplog.text


async def test_order_is_mark_then_dump_then_sweep_then_retention(tmp_path: Path) -> None:
    events: list[str] = []

    async def recording_backup(settings: object, keyring: object, **options: Any) -> Any:
        events.append("dump")
        return SimpleNamespace(directory=tmp_path)

    outcome = await run_backup_pass(
        _FakeEngine(_FakeConnection(acquired=True)),  # type: ignore[arg-type]
        object(),  # type: ignore[arg-type]
        object(),  # type: ignore[arg-type]
        create_backup=recording_backup,
        sweep=lambda _d, **_k: events.append("sweep"),  # type: ignore[arg-type,return-value]
        write_mark=lambda _d: events.append("mark"),
        purge=lambda _d: events.append("purge"),  # type: ignore[arg-type,return-value]
        instance_directory=tmp_path,
    )
    assert outcome.status is BackupPassStatus.DONE
    assert events == ["mark", "dump", "sweep", "purge"]


async def test_the_sweep_always_runs_after_a_good_dump_with_no_directory_from_the_caller(
    tmp_path: Path,
) -> None:
    calls: list[tuple[Path, Path | None]] = []

    def recording_sweep(directory: Path, *, exclude: Path | None = None) -> None:
        calls.append((directory, exclude))

    backup = _Backup()
    outcome = await _run(_FakeConnection(acquired=True), backup, tmp_path, sweep=recording_sweep)
    assert outcome.status is BackupPassStatus.DONE
    assert len(calls) == 1


async def test_the_sweep_gets_the_parent_of_the_new_copy_and_excludes_the_new_copy(
    tmp_path: Path,
) -> None:
    calls: list[tuple[Path, Path | None]] = []

    def recording_sweep(directory: Path, *, exclude: Path | None = None) -> None:
        calls.append((directory, exclude))

    backup = _Backup()
    await _run(_FakeConnection(acquired=True), backup, tmp_path, sweep=recording_sweep)
    assert calls == [(backup.result.directory.parent, backup.result.directory)]


async def test_a_failing_dump_does_not_sweep(tmp_path: Path) -> None:
    calls: list[Path] = []
    outcome = await _run(
        _FakeConnection(acquired=True),
        _Backup(error=OSError("disco lleno")),
        tmp_path,
        sweep=lambda directory, **_k: calls.append(directory),
    )
    assert outcome.status is BackupPassStatus.FAILED
    assert calls == []


async def test_a_failing_attempt_mark_does_not_cost_the_backup_and_is_named(tmp_path: Path) -> None:
    boom = OSError("disco de solo lectura")

    def failing_mark(_directory: Path) -> None:
        raise boom

    backup = _Backup()
    outcome = await _run(_FakeConnection(acquired=True), backup, tmp_path, write_mark=failing_mark)
    assert outcome.status is BackupPassStatus.DONE
    assert backup.calls == 1
    assert outcome.attempt_mark_error is boom


async def test_a_manual_pass_refuses_before_dumping_when_the_mark_cannot_be_written(tmp_path: Path) -> None:
    boom = OSError("disco de solo lectura")

    def failing_mark(_directory: Path) -> None:
        raise boom

    backup = _Backup()
    events: list[str] = []
    outcome = await _run(
        _FakeConnection(acquired=True),
        backup,
        tmp_path,
        write_mark=failing_mark,
        sweep=lambda _d, **_k: events.append("sweep"),
        purge=lambda _d: events.append("purge"),
        require_attempt_mark=True,
    )
    assert outcome.status is BackupPassStatus.SKIPPED_ATTEMPT_MARK_UNWRITABLE
    assert outcome.attempt_mark_error is boom
    # El punto: sin volcado no hay `.partial`.
    assert backup.calls == 0 and events == []


async def test_a_manual_pass_with_a_good_mark_backs_up_normally(tmp_path: Path) -> None:
    backup = _Backup()
    outcome = await _run(_FakeConnection(acquired=True), backup, tmp_path, require_attempt_mark=True)
    assert outcome.status is BackupPassStatus.DONE
    assert backup.calls == 1
    assert outcome.attempt_mark_error is None


async def test_a_failing_sweep_does_not_fail_the_backup_and_is_named(tmp_path: Path) -> None:
    boom = OSError("no se puede listar")

    def failing_sweep(_directory: Path, **_kwargs: Any) -> None:
        raise boom

    backup = _Backup()
    outcome = await _run(
        _FakeConnection(acquired=True),
        backup,
        tmp_path,
        sweep=failing_sweep,
    )
    assert outcome.status is BackupPassStatus.DONE
    assert backup.calls == 1
    assert outcome.partial_sweep_error is boom


async def test_a_busy_lock_writes_no_mark(tmp_path: Path) -> None:
    marks: list[Path] = []
    outcome = await _run(
        _FakeConnection(acquired=False), _Backup(), tmp_path, write_mark=marks.append
    )
    assert outcome.status is BackupPassStatus.SKIPPED_LOCK_BUSY
    assert marks == []
