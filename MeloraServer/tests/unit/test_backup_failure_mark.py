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
    BackupHealthState,
    UnreadableAttemptMarkError,
    decide_backup_health,
    read_attempt_mark,
    read_backup_health,
    write_attempt_mark,
)
from melora.backup.retention import FUTURE_CLOCK_SLACK, MANIFEST_NAME_TOLERANCE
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
        good = tmp_path / (MARK + timedelta(seconds=40)).strftime(failure_mark.TIMESTAMP_FORMAT)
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
        _make_backup(backups, (MARK + timedelta(seconds=40)).strftime(failure_mark.TIMESTAMP_FORMAT))

        state = read_backup_health(instance_volume, backups, configured=True, lock_held=False, now=NOW)

        assert state is BackupHealthState.ok
