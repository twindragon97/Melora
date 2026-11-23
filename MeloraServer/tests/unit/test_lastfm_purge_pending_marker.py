"""Marcador `lastfm-purge-pending`: que escribe, que NO escribe y que no hay datos de usuario en el."""

from __future__ import annotations

import os
import re
import stat
import uuid
from datetime import UTC, datetime

from melora.lastfm.purge_pending_marker import (
    PURGE_COMMAND,
    PURGE_PENDING_MARKER_NAME,
    clear_purge_pending_marker,
    write_purge_pending_marker,
)

_NOW = datetime(2026, 11, 23, 10, 0, tzinfo=UTC)


def test_writes_the_marker_with_what_the_operator_needs(tmp_path) -> None:
    assert write_purge_pending_marker(tmp_path, unlink_lines=3, now=_NOW) is True

    content = (tmp_path / PURGE_PENDING_MARKER_NAME).read_text(encoding="utf-8")
    assert PURGE_COMMAND in content
    assert "2026-11-23T10:00:00+00:00" in content
    assert ": 3\n" in content
    assert "cachés compartidas" in content


def test_the_marker_carries_no_user_data(tmp_path) -> None:
    write_purge_pending_marker(tmp_path, unlink_lines=2, now=_NOW)

    content = (tmp_path / PURGE_PENDING_MARKER_NAME).read_text(encoding="utf-8")
    assert not re.search(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", content)  # user_id
    assert not re.search(r"[0-9a-f]{32}", content)  # digest o seudonimo en hex
    assert str(uuid.UUID(int=0)) not in content


def test_the_marker_is_private_and_leaves_no_temporary_file(tmp_path) -> None:
    write_purge_pending_marker(tmp_path, unlink_lines=1, now=_NOW)

    assert [path.name for path in tmp_path.iterdir()] == [PURGE_PENDING_MARKER_NAME]
    if os.name != "nt":
        assert stat.S_IMODE((tmp_path / PURGE_PENDING_MARKER_NAME).stat().st_mode) == 0o600


def test_an_existing_marker_is_kept_with_its_first_detection_date(tmp_path) -> None:
    write_purge_pending_marker(tmp_path, unlink_lines=1, now=_NOW)

    assert write_purge_pending_marker(tmp_path, unlink_lines=9, now=datetime(2027, 1, 1, tzinfo=UTC)) is False

    content = (tmp_path / PURGE_PENDING_MARKER_NAME).read_text(encoding="utf-8")
    assert "2026-11-23" in content and "2027" not in content


def test_clearing_removes_the_marker_and_tolerates_its_absence(tmp_path) -> None:
    write_purge_pending_marker(tmp_path, unlink_lines=1, now=_NOW)

    clear_purge_pending_marker(tmp_path)
    clear_purge_pending_marker(tmp_path)

    assert not (tmp_path / PURGE_PENDING_MARKER_NAME).exists()
