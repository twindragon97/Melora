"""P3-1: validar una copia antes de restaurarla y escribir el marcador S1. Ficheros y JSON, sin base de datos."""

from __future__ import annotations

import hashlib
import json
import os
from datetime import UTC, datetime
from pathlib import Path

import pytest

from melora.backup.errors import BackupError
from melora.backup.manifest import MANIFEST_FILE_NAME, MAX_STRING_LENGTH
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
#: Una copia buena se llama como su marca de tiempo (`TIMESTAMP_FORMAT`).
GOOD_NAME = "20261121T100100Z"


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
    started_at: str = "2026-11-21T10:01:00Z",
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
        "started_at": started_at,
        "finished_at": "2026-11-21T10:02:00Z",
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
    backup = _build_backup(tmp_path / GOOD_NAME)
    plan = validate_backup(backup)
    assert plan.manifest.instance_id == "instancia-de-prueba"
    assert plan.backup_directory == backup
    assert plan.dump_file == backup / "database.dump"
    assert plan.journal_file == backup / "journal.jsonl"
    assert plan.media_directory == backup / "media"
    assert plan.artwork_directory == backup / "artwork"
    assert plan.avatars_directory == backup / "avatars"


def test_directory_being_purged_is_refused_even_with_intact_manifest_and_dump(tmp_path: Path) -> None:
    # Un borrado interrumpido conserva manifiesto y volcado integros: sin mirar el nombre pasaria por buena.
    backup = _build_backup(tmp_path / f"{GOOD_NAME}.purging")
    with pytest.raises(BackupError, match="borrando y quedo a medias"):
        validate_backup(backup)


def test_unfinished_backup_is_refused(tmp_path: Path) -> None:
    backup = _build_backup(tmp_path / f"{GOOD_NAME}.partial")
    with pytest.raises(BackupError, match="sin terminar"):
        validate_backup(backup)


@pytest.mark.parametrize("name", ["copia", "2026-11-21", "20261121T100100"])
def test_directory_not_named_as_timestamp_is_refused(tmp_path: Path, name: str) -> None:
    backup = _build_backup(tmp_path / name)
    with pytest.raises(BackupError, match="no se llama como una marca de tiempo"):
        validate_backup(backup)


def test_far_future_utc_started_at_is_refused(tmp_path: Path) -> None:
    # Un started_at lejano en UTC no desborda y haria borrar un aviso de purgado de Last.fm confirmado y valido.
    backup = _build_backup(tmp_path / GOOD_NAME, started_at="9999-12-31T23:59:59Z")
    with pytest.raises(BackupError, match="mismo instante"):
        validate_backup(backup)


@pytest.mark.parametrize("started_at", ["ayer", "2026-11-21T10:01:00+00:00", "2026-11-21 10:01:00"])
def test_unparseable_started_at_is_refused(tmp_path: Path, started_at: str) -> None:
    backup = _build_backup(tmp_path / GOOD_NAME, started_at=started_at)
    with pytest.raises(BackupError, match="started_at del manifiesto no tiene el formato"):
        validate_backup(backup)


@pytest.mark.parametrize("started_at", ["2026-11-21T10:00:59Z", "2026-11-21T10:01:00Z", "2026-11-21T10:01:02Z"])
def test_started_at_within_rounding_tolerance_is_accepted(tmp_path: Path, started_at: str) -> None:
    backup = _build_backup(tmp_path / GOOD_NAME, started_at=started_at)
    assert validate_backup(backup).backup_directory == backup


@pytest.mark.parametrize("started_at", ["2026-11-21T10:01:03Z", "2026-11-21T10:00:00Z", "2026-11-21T10:05:00Z"])
def test_started_at_minutes_away_from_name_is_refused(tmp_path: Path, started_at: str) -> None:
    backup = _build_backup(tmp_path / GOOD_NAME, started_at=started_at)
    with pytest.raises(BackupError, match="mismo instante"):
        validate_backup(backup)


def test_missing_manifest_is_refused(tmp_path: Path) -> None:
    (tmp_path / GOOD_NAME).mkdir()
    with pytest.raises(BackupError, match="no tiene manifest.json"):
        validate_backup(tmp_path / GOOD_NAME)


def test_unreadable_manifest_is_refused(tmp_path: Path) -> None:
    backup = _build_backup(tmp_path / GOOD_NAME)
    (backup / MANIFEST_FILE_NAME).write_text("{no es json", encoding="utf-8")
    with pytest.raises(BackupError, match="no se puede leer manifest.json"):
        validate_backup(backup)


def test_unknown_manifest_version_is_refused(tmp_path: Path) -> None:
    backup = _build_backup(tmp_path / GOOD_NAME, manifest_version=99)
    with pytest.raises(BackupError, match="manifest_version 99 no soportada"):
        validate_backup(backup)


def test_dump_sha256_mismatch_is_refused(tmp_path: Path) -> None:
    backup = _build_backup(tmp_path / GOOD_NAME, dump_sha="0" * 64)
    with pytest.raises(BackupError, match="sha256 del volcado"):
        validate_backup(backup)


def test_dump_size_mismatch_is_refused(tmp_path: Path) -> None:
    backup = _build_backup(tmp_path / GOOD_NAME)
    (backup / "database.dump").write_bytes(DUMP_BYTES + b"x")
    with pytest.raises(BackupError, match="mide"):
        validate_backup(backup)


def test_missing_dump_is_refused(tmp_path: Path) -> None:
    backup = _build_backup(tmp_path / GOOD_NAME, dump=None)
    with pytest.raises(BackupError, match="falta el volcado"):
        validate_backup(backup)


def test_dump_without_custom_header_is_refused(tmp_path: Path) -> None:
    # Hash y tamano coherentes: lo unico que falla es la cabecera.
    backup = _build_backup(tmp_path / GOOD_NAME, dump=b"-- SQL plano, no custom\n")
    with pytest.raises(BackupError, match="no empieza por"):
        validate_backup(backup)


def test_unknown_alembic_revision_is_refused(tmp_path: Path) -> None:
    backup = _build_backup(tmp_path / GOOD_NAME, alembic_revision="0999_inventada")
    with pytest.raises(BackupError, match="imagen igual o posterior"):
        validate_backup(backup)


def test_real_alembic_revision_is_accepted(tmp_path: Path) -> None:
    assert REAL_REVISION in known_alembic_revisions()
    assert isinstance(validate_backup(_build_backup(tmp_path / GOOD_NAME)), RestorePlan)


def test_missing_journal_block_is_refused(tmp_path: Path) -> None:
    backup = _build_backup(tmp_path / GOOD_NAME, with_journal_block=False)
    with pytest.raises(BackupError, match="no tiene el bloque journal_export"):
        validate_backup(backup)


def test_missing_journal_file_is_refused(tmp_path: Path) -> None:
    backup = _build_backup(tmp_path / GOOD_NAME, journal=None)
    with pytest.raises(BackupError, match="falta el fichero del diario"):
        validate_backup(backup)


def test_journal_sha256_mismatch_is_refused(tmp_path: Path) -> None:
    backup = _build_backup(tmp_path / GOOD_NAME, journal_sha="0" * 64)
    with pytest.raises(BackupError, match="sha256 del diario"):
        validate_backup(backup)


def test_marker_is_written_with_backup_and_instance(tmp_path: Path) -> None:
    plan = validate_backup(_build_backup(tmp_path / GOOD_NAME))
    instance = tmp_path / "instance"
    instance.mkdir()
    clock = lambda: datetime(2026, 11, 21, 12, 0, tzinfo=UTC)  # noqa: E731

    result = write_restore_marker(instance, plan, clock)

    assert result.created is True
    assert result.path == instance / RESTORE_MARKER_NAME
    text = result.path.read_text(encoding="utf-8")
    assert GOOD_NAME in text
    assert "instancia-de-prueba" in text
    assert "2026-11-21T12:00:00" in text
    assert "compuerta de restauracion esta cerrada" in text
    assert str(tmp_path) not in text
    assert [p.name for p in instance.iterdir()] == [RESTORE_MARKER_NAME]


@pytest.mark.skipif(os.name == "nt", reason="los modos POSIX no se miden en Windows")
def test_marker_mode_is_0600(tmp_path: Path) -> None:
    plan = validate_backup(_build_backup(tmp_path / GOOD_NAME))
    instance = tmp_path / "instance"
    instance.mkdir()
    result = write_restore_marker(instance, plan)
    assert (result.path.stat().st_mode & 0o777) == 0o600


def test_existing_marker_is_left_untouched(tmp_path: Path) -> None:
    plan = validate_backup(_build_backup(tmp_path / GOOD_NAME))
    instance = tmp_path / "instance"
    instance.mkdir()
    (instance / RESTORE_MARKER_NAME).write_text("restauracion anterior", encoding="utf-8")

    result = write_restore_marker(instance, plan)

    assert result.created is False
    assert (instance / RESTORE_MARKER_NAME).read_text(encoding="utf-8") == "restauracion anterior"
    assert [p.name for p in instance.iterdir()] == [RESTORE_MARKER_NAME]


def test_undeterminable_marker_raises_and_writes_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # El EACCES real no se reproduce en este Windows: se simula haciendo que `lstat` falle solo para el marcador.
    # En Linux (produccion) `os.path.lexists` pasaria por ese `lstat` y daria False: se escribiria sin saber.
    plan = validate_backup(_build_backup(tmp_path / GOOD_NAME))
    instance = tmp_path / "instance"
    instance.mkdir()
    real_lstat = os.lstat

    def lstat_refusing_the_marker(path: object, *args: object, **kwargs: object) -> object:
        if Path(str(path)).name == RESTORE_MARKER_NAME:
            raise PermissionError(13, "denegado")
        return real_lstat(path, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(os, "lstat", lstat_refusing_the_marker)

    with pytest.raises(OSError, match="no se pudo comprobar") as raised:
        write_restore_marker(instance, plan)

    assert str(tmp_path) not in str(raised.value)
    assert list(instance.iterdir()) == []


def test_dangling_symlink_marker_counts_as_existing(tmp_path: Path) -> None:
    plan = validate_backup(_build_backup(tmp_path / GOOD_NAME))
    instance = tmp_path / "instance"
    instance.mkdir()
    try:
        (instance / RESTORE_MARKER_NAME).symlink_to(tmp_path / "no-existe")
    except OSError as error:
        pytest.skip(f"no se pueden crear enlaces simbolicos aqui: {error}")

    result = write_restore_marker(instance, plan)

    assert result.created is False
    assert [p.name for p in instance.iterdir()] == [RESTORE_MARKER_NAME]


def _rewrite_journal_block(backup: Path, **changes: object) -> None:
    manifest_path = backup / MANIFEST_FILE_NAME
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["journal_export"].update(changes)
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")


@pytest.mark.parametrize(
    ("field", "value", "reason"),
    [
        ("file", "\x1b[2Jx", "caracteres de control"),
        ("file", "\ud800", "codificar"),
        ("file", "a" * (MAX_STRING_LENGTH + 1), "supera"),
        ("sha256", "\x1b[2Jx", "caracteres de control"),
    ],
)
def test_a_hostile_journal_export_text_is_an_invalid_manifest_before_touching_disk(
    tmp_path: Path, field: str, value: str, reason: str
) -> None:
    backup = _build_backup(tmp_path / GOOD_NAME)
    _rewrite_journal_block(backup, **{field: value})

    with pytest.raises(BackupError, match=f"journal_export.{field}.*{reason}"):
        validate_backup(backup)


def test_a_journal_export_last_generation_of_zero_is_rejected(tmp_path: Path) -> None:
    backup = _build_backup(tmp_path / GOOD_NAME)
    _rewrite_journal_block(backup, last_generation=0)

    with pytest.raises(BackupError, match="'last_generation'"):
        validate_backup(backup)


def test_restore_prints_no_escape_sequence_from_a_hostile_journal_export_file(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    from argparse import Namespace

    from melora.entrypoints import cli
    from tests.unit.test_backup_restore import _settings

    backup = _build_backup(tmp_path / GOOD_NAME)
    _rewrite_journal_block(backup, file="\x1b[2Jx")

    code = cli._restore(_settings(), Namespace(backup_directory=str(backup), yes=True))

    captured = capsys.readouterr()
    assert code == 2
    assert "Copia no válida" in captured.err
    assert "\x1b" not in captured.out
    assert "\x1b" not in captured.err
