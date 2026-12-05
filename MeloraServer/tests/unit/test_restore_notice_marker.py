"""Pruebas del aviso persistente de frescura no probada tras restaurar."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import pytest

from melora.backup import restore_notice_marker as module
from melora.backup.restore_notice_marker import (
    RESTORE_NOTICE_MARKER_NAME,
    RestoreNoticeState,
    raise_restore_notice,
    read_restore_notice,
    withdraw_restore_notice,
)

RAISED = datetime(2026, 12, 5, 10, 0, tzinfo=UTC)
MARK = datetime(2026, 12, 1, 8, 30, tzinfo=UTC)


def _marker(directory: Path) -> Path:
    return directory / RESTORE_NOTICE_MARKER_NAME


def _plant(directory: Path, content: bytes | str) -> None:
    data = content.encode() if isinstance(content, str) else content
    _marker(directory).write_bytes(data)


def test_round_trip_with_backup_mark(tmp_path) -> None:
    raise_restore_notice(tmp_path, RAISED, MARK)
    notice = read_restore_notice(tmp_path)
    assert notice.state is RestoreNoticeState.RAISED
    assert notice.raised_at == RAISED
    assert notice.backup_mark == MARK


def test_round_trip_without_backup_mark(tmp_path) -> None:
    raise_restore_notice(tmp_path, RAISED, None)
    notice = read_restore_notice(tmp_path)
    assert notice.state is RestoreNoticeState.RAISED
    assert notice.raised_at == RAISED
    assert notice.backup_mark is None


def test_dates_with_another_offset_come_back_as_the_same_instant_in_utc(tmp_path) -> None:
    plus_two = timezone(timedelta(hours=2))
    raise_restore_notice(tmp_path, RAISED.astimezone(plus_two), MARK.astimezone(plus_two))
    notice = read_restore_notice(tmp_path)
    assert notice.raised_at == RAISED
    assert notice.backup_mark == MARK


def test_a_second_notice_overwrites_the_first(tmp_path) -> None:
    raise_restore_notice(tmp_path, RAISED, MARK)
    later = RAISED + timedelta(days=1)
    raise_restore_notice(tmp_path, later, None)
    notice = read_restore_notice(tmp_path)
    assert notice.raised_at == later
    assert notice.backup_mark is None


def test_absent_notice_reads_as_none(tmp_path) -> None:
    notice = read_restore_notice(tmp_path)
    assert notice.state is RestoreNoticeState.NONE
    assert notice.raised_at is None
    assert notice.backup_mark is None


def test_no_temporary_is_left_after_writing(tmp_path) -> None:
    raise_restore_notice(tmp_path, RAISED, MARK)
    assert [entry.name for entry in tmp_path.iterdir()] == [RESTORE_NOTICE_MARKER_NAME]


def test_a_naive_raised_at_is_rejected_and_writes_nothing(tmp_path) -> None:
    with pytest.raises(ValueError, match="raised_at"):
        raise_restore_notice(tmp_path, datetime(2026, 12, 5, 10, 0), MARK)
    assert list(tmp_path.iterdir()) == []


def test_a_naive_backup_mark_is_rejected_and_writes_nothing(tmp_path) -> None:
    with pytest.raises(ValueError, match="backup_mark"):
        raise_restore_notice(tmp_path, RAISED, datetime(2026, 12, 1, 8, 30))
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize(
    "content",
    [
        pytest.param(b"", id="empty"),
        pytest.param(b"\xff\xfe no es utf-8", id="not-utf8"),
        pytest.param("basura", id="garbage"),
        pytest.param("[]", id="json-list"),
        pytest.param("null", id="json-null"),
        pytest.param('"2026-12-05T10:00:00+00:00"', id="json-string"),
        pytest.param(json.dumps({"raised_at": "2026-12-05T10:00:00+00:00"}), id="missing-key"),
        pytest.param(
            json.dumps({"raised_at": "2026-12-05T10:00:00+00:00", "backup_mark": None, "extra": 1}), id="extra-key"
        ),
        pytest.param(json.dumps({"raised_at": "2026-12-05T10:00:00", "backup_mark": None}), id="naive-raised-at"),
        pytest.param(
            json.dumps({"raised_at": "2026-12-05T10:00:00+00:00", "backup_mark": "2026-12-01T08:30:00"}),
            id="naive-backup-mark",
        ),
        pytest.param(json.dumps({"raised_at": "ayer", "backup_mark": None}), id="not-a-date"),
        pytest.param(json.dumps({"raised_at": 5, "backup_mark": None}), id="raised-at-not-a-string"),
        pytest.param(json.dumps({"raised_at": None, "backup_mark": None}), id="raised-at-null"),
        pytest.param(
            json.dumps({"raised_at": "0001-01-01T00:00:00+05:00", "backup_mark": None}), id="date-overflowing-utc"
        ),
    ],
)
def test_unreadable_content_is_unverifiable_not_an_error(tmp_path, content) -> None:
    _plant(tmp_path, content)
    notice = read_restore_notice(tmp_path)
    assert notice.state is RestoreNoticeState.UNVERIFIABLE
    assert notice.raised_at is None
    assert notice.backup_mark is None


def test_a_file_over_the_cap_is_unverifiable_even_if_it_starts_valid(tmp_path) -> None:
    valid = json.dumps({"raised_at": "2026-12-05T10:00:00+00:00", "backup_mark": None})
    _plant(tmp_path, valid + " " * 2048)
    assert read_restore_notice(tmp_path).state is RestoreNoticeState.UNVERIFIABLE


def test_a_directory_with_the_name_is_unverifiable(tmp_path) -> None:
    _marker(tmp_path).mkdir()
    assert read_restore_notice(tmp_path).state is RestoreNoticeState.UNVERIFIABLE


def test_a_symlink_is_unverifiable_and_not_followed(tmp_path) -> None:
    target = tmp_path / "otro"
    raise_restore_notice(tmp_path, RAISED, MARK)
    _marker(tmp_path).replace(target)
    try:
        _marker(tmp_path).symlink_to(target)
    except OSError:
        pytest.skip("no se pueden crear enlaces simbolicos en esta maquina")
    assert read_restore_notice(tmp_path).state is RestoreNoticeState.UNVERIFIABLE


def test_a_read_error_is_unverifiable_not_an_exception(tmp_path, monkeypatch) -> None:
    # Cambiar permisos de un directorio no es fiable en Windows: se simula el fallo del lector.
    def denied(path: Path, limit: int) -> bytes:
        raise PermissionError("denegado")

    raise_restore_notice(tmp_path, RAISED, MARK)
    monkeypatch.setattr(module, "read_regular_file_capped", denied)
    assert read_restore_notice(tmp_path).state is RestoreNoticeState.UNVERIFIABLE


def test_withdraw_removes_an_existing_notice(tmp_path) -> None:
    raise_restore_notice(tmp_path, RAISED, MARK)
    assert withdraw_restore_notice(tmp_path) is True
    assert not _marker(tmp_path).exists()
    assert read_restore_notice(tmp_path).state is RestoreNoticeState.NONE


def test_withdraw_of_an_absent_notice_is_false(tmp_path) -> None:
    assert withdraw_restore_notice(tmp_path) is False


def test_withdraw_removes_a_link_and_not_its_target(tmp_path) -> None:
    target = tmp_path / "destino"
    target.write_text("no tocar")
    try:
        _marker(tmp_path).symlink_to(target)
    except OSError:
        pytest.skip("no se pueden crear enlaces simbolicos en esta maquina")
    assert withdraw_restore_notice(tmp_path) is True
    assert not _marker(tmp_path).is_symlink()
    assert target.read_text() == "no tocar"


def test_withdraw_propagates_other_io_errors(tmp_path) -> None:
    _marker(tmp_path).mkdir()
    with pytest.raises(OSError):
        withdraw_restore_notice(tmp_path)
