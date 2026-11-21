"""P3-1: validar una copia antes de restaurarla y escribir el marcador S1. Ficheros y JSON, sin base de datos."""

from __future__ import annotations

import hashlib
import json
import os
from datetime import UTC, datetime
from pathlib import Path

import pytest

from melora.backup.errors import BackupError
from melora.backup.manifest import MANIFEST_FILE_NAME
from melora.backup.restore_plan import (
    RESTORE_MARKER_NAME,
    RestorePlan,
    known_alembic_revisions,
    validate_backup,
    write_restore_marker,
)

REAL_REVISION = "0076_backup_role_read_grants"
DUMP_BYTES = b"PGDMP" + b"\x01" * 64
JOURNAL_BYTES = b'{"line":1}\n'


def _sha(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def _build_backup(
    directory: Path,
    *,
    dump: bytes | None = DUMP_BYTES,
    dump_sha: str | None = None,
    alembic_revision: str = REAL_REVISION,
    journal: bytes | None = JOURNAL_BYTES,
    journal_sha: str | None = None,
    with_journal_block: bool = True,
    manifest_version: int = 1,
) -> Path:
    directory.mkdir(parents=True)
    body = DUMP_BYTES if dump is None else dump
    if dump is not None:
        (directory / "database.dump").write_bytes(dump)
    if journal is not None:
        (directory / "journal.jsonl").write_bytes(journal)
    manifest = {
        "manifest_version": manifest_version,
        "instance_id": "instancia-de-prueba",
        "started_at": "2026-11-21T10:00:00Z",
        "finished_at": "2026-11-21T10:01:00Z",
        "database": {
            "file": "database.dump",
            "format": "custom",
            "sha256": dump_sha or _sha(body),
            "bytes": len(body),
            "alembic_revision": alembic_revision,
            "journal_generation": 3,
            "pg_dump_version": "17.0",
            "server_version": "17.0",
        },
        "keyring": {"key_versions_required": [1], "digest_key_versions_required": [1]},
        "files": None,
        "journal_export": (
            {
                "file": "journal.jsonl",
                "sha256": journal_sha or _sha(JOURNAL_BYTES),
                "lines": 1,
                "last_generation": 3,
                "last_sha256": "ab",
                "key_version": 1,
                "mac": "cd",
            }
            if with_journal_block
            else None
        ),
    }
    (directory / MANIFEST_FILE_NAME).write_text(json.dumps(manifest), encoding="utf-8")
    return directory


def test_good_backup_returns_plan_with_paths(tmp_path: Path) -> None:
    backup = _build_backup(tmp_path / "copia")
    plan = validate_backup(backup)
    assert plan.manifest.instance_id == "instancia-de-prueba"
    assert plan.backup_directory == backup
    assert plan.dump_file == backup / "database.dump"
    assert plan.journal_file == backup / "journal.jsonl"
    assert plan.media_directory == backup / "media"
    assert plan.artwork_directory == backup / "artwork"
    assert plan.avatars_directory == backup / "avatars"


def test_missing_manifest_is_refused(tmp_path: Path) -> None:
    (tmp_path / "copia").mkdir()
    with pytest.raises(BackupError, match="no tiene manifest.json"):
        validate_backup(tmp_path / "copia")


def test_unreadable_manifest_is_refused(tmp_path: Path) -> None:
    backup = _build_backup(tmp_path / "copia")
    (backup / MANIFEST_FILE_NAME).write_text("{no es json", encoding="utf-8")
    with pytest.raises(BackupError, match="no se puede leer manifest.json"):
        validate_backup(backup)


def test_unknown_manifest_version_is_refused(tmp_path: Path) -> None:
    backup = _build_backup(tmp_path / "copia", manifest_version=99)
    with pytest.raises(BackupError, match="manifest_version 99 no soportada"):
        validate_backup(backup)


def test_dump_sha256_mismatch_is_refused(tmp_path: Path) -> None:
    backup = _build_backup(tmp_path / "copia", dump_sha="0" * 64)
    with pytest.raises(BackupError, match="sha256 del volcado"):
        validate_backup(backup)


def test_dump_size_mismatch_is_refused(tmp_path: Path) -> None:
    backup = _build_backup(tmp_path / "copia")
    (backup / "database.dump").write_bytes(DUMP_BYTES + b"x")
    with pytest.raises(BackupError, match="mide"):
        validate_backup(backup)


def test_missing_dump_is_refused(tmp_path: Path) -> None:
    backup = _build_backup(tmp_path / "copia", dump=None)
    with pytest.raises(BackupError, match="falta el volcado"):
        validate_backup(backup)


def test_dump_without_custom_header_is_refused(tmp_path: Path) -> None:
    # Hash y tamano coherentes: lo unico que falla es la cabecera.
    backup = _build_backup(tmp_path / "copia", dump=b"-- SQL plano, no custom\n")
    with pytest.raises(BackupError, match="no empieza por"):
        validate_backup(backup)


def test_unknown_alembic_revision_is_refused(tmp_path: Path) -> None:
    backup = _build_backup(tmp_path / "copia", alembic_revision="0999_inventada")
    with pytest.raises(BackupError, match="imagen igual o posterior"):
        validate_backup(backup)


def test_real_alembic_revision_is_accepted(tmp_path: Path) -> None:
    assert REAL_REVISION in known_alembic_revisions()
    assert isinstance(validate_backup(_build_backup(tmp_path / "copia")), RestorePlan)


def test_missing_journal_block_is_refused(tmp_path: Path) -> None:
    backup = _build_backup(tmp_path / "copia", with_journal_block=False)
    with pytest.raises(BackupError, match="no tiene el bloque journal_export"):
        validate_backup(backup)


def test_missing_journal_file_is_refused(tmp_path: Path) -> None:
    backup = _build_backup(tmp_path / "copia", journal=None)
    with pytest.raises(BackupError, match="falta el fichero del diario"):
        validate_backup(backup)


def test_journal_sha256_mismatch_is_refused(tmp_path: Path) -> None:
    backup = _build_backup(tmp_path / "copia", journal_sha="0" * 64)
    with pytest.raises(BackupError, match="sha256 del diario"):
        validate_backup(backup)


def test_marker_is_written_with_backup_and_instance(tmp_path: Path) -> None:
    plan = validate_backup(_build_backup(tmp_path / "copia-20261121"))
    instance = tmp_path / "instance"
    instance.mkdir()
    clock = lambda: datetime(2026, 11, 21, 12, 0, tzinfo=UTC)  # noqa: E731

    result = write_restore_marker(instance, plan, clock)

    assert result.created is True
    assert result.path == instance / RESTORE_MARKER_NAME
    text = result.path.read_text(encoding="utf-8")
    assert "copia-20261121" in text
    assert "instancia-de-prueba" in text
    assert "2026-11-21T12:00:00" in text
    assert "compuerta de restauracion esta cerrada" in text
    assert str(tmp_path) not in text
    assert [p.name for p in instance.iterdir()] == [RESTORE_MARKER_NAME]


@pytest.mark.skipif(os.name == "nt", reason="los modos POSIX no se miden en Windows")
def test_marker_mode_is_0600(tmp_path: Path) -> None:
    plan = validate_backup(_build_backup(tmp_path / "copia"))
    instance = tmp_path / "instance"
    instance.mkdir()
    result = write_restore_marker(instance, plan)
    assert (result.path.stat().st_mode & 0o777) == 0o600


def test_existing_marker_is_left_untouched(tmp_path: Path) -> None:
    plan = validate_backup(_build_backup(tmp_path / "copia"))
    instance = tmp_path / "instance"
    instance.mkdir()
    (instance / RESTORE_MARKER_NAME).write_text("restauracion anterior", encoding="utf-8")

    result = write_restore_marker(instance, plan)

    assert result.created is False
    assert (instance / RESTORE_MARKER_NAME).read_text(encoding="utf-8") == "restauracion anterior"
    assert [p.name for p in instance.iterdir()] == [RESTORE_MARKER_NAME]
