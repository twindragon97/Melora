"""Una marca de copia tiene una sola forma escrita: `strptime` acepta campos sin ceros y eso no vale."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest

from melora.backup.database_dump import parse_backup_mark
from melora.backup.errors import BackupError
from melora.backup.restore_plan import check_directory_name
from melora.backup.retention import is_backup_name

CANONICAL = "20261015T030000Z"
SHORT_FORMS = ["2026101T030000Z", "2026115T030000Z", "20261015T03000Z", "20261015T3000Z", "2026-10-15T03:00:00Z"]


def test_a_canonical_mark_parses_to_its_utc_instant() -> None:
    assert parse_backup_mark(CANONICAL) == datetime(2026, 10, 15, 3, 0, 0, tzinfo=UTC)


@pytest.mark.parametrize("name", SHORT_FORMS)
def test_a_non_canonical_mark_does_not_parse(name: str) -> None:
    assert parse_backup_mark(name) is None


def test_the_short_form_reads_as_a_different_instant_with_plain_strptime() -> None:
    # Documenta el defecto: sin la comprobacion canonica, la forma corta se leeria como el 1 de octubre.
    assert datetime.strptime("2026101T030000Z", "%Y%m%dT%H%M%SZ") == datetime(2026, 10, 1, 3, 0, 0)


@pytest.mark.parametrize("name", SHORT_FORMS)
def test_is_backup_name_rejects_the_short_forms(name: str) -> None:
    assert not is_backup_name(name)


def test_is_backup_name_accepts_the_canonical_mark() -> None:
    assert is_backup_name(CANONICAL)


def test_check_directory_name_rejects_the_short_form() -> None:
    with pytest.raises(BackupError, match="no se llama como una marca de tiempo"):
        check_directory_name(Path("backups") / "2026101T030000Z")


def test_check_directory_name_accepts_the_canonical_mark() -> None:
    check_directory_name(Path("backups") / CANONICAL)
