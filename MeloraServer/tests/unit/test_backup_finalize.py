"""La costura entre el volcado y la finalizacion (M25 P2c-1): el manifiesto se escribe una sola vez, el ultimo."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from melora.backup.database_dump import DumpedDatabase, finalize_backup
from melora.backup.manifest import read_manifest

_NOW = datetime(2026, 11, 21, 10, 0, 0, tzinfo=UTC)


def _dumped(root: Path) -> DumpedDatabase:
    instance_dir = root / "instance-1"
    partial_dir = instance_dir / "20261121T100000Z.partial"
    partial_dir.mkdir(parents=True)
    (partial_dir / "database.dump").write_bytes(b"PGDMP")
    return DumpedDatabase(
        partial_dir=partial_dir,
        instance_dir=instance_dir,
        started=_NOW,
        instance_id="instance-1",
        alembic_revision="0076",
        journal_generation=3,
        key_versions=(1,),
        digest_key_versions=(1,),
        server_version="16.4",
        pg_dump_version="pg_dump (PostgreSQL) 16.4",
        dump_sha256="a" * 64,
        dump_bytes=5,
    )


def test_finalizing_with_a_files_block_writes_it_into_the_manifest(tmp_path: Path) -> None:
    block = {"count": 2, "bytes": 10}

    result = finalize_backup(_dumped(tmp_path), files=block, clock=lambda: _NOW)

    on_disk = read_manifest(result.directory / "manifest.json")
    assert on_disk.files == block
    assert on_disk.journal_export is None
    assert not result.directory.name.endswith(".partial")


def test_finalizing_without_the_optional_blocks_writes_null_in_both(tmp_path: Path) -> None:
    result = finalize_backup(_dumped(tmp_path), clock=lambda: _NOW)

    on_disk = read_manifest(result.directory / "manifest.json")
    assert on_disk.files is None
    assert on_disk.journal_export is None
    assert '"files": null' in (result.directory / "manifest.json").read_text(encoding="utf-8")
