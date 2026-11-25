"""Manifiesto de copia de seguridad (M25 P2b-1): modelo, lector validado y escritor atomico."""

from __future__ import annotations

import json
import os
import stat
from dataclasses import replace
from pathlib import Path

import pytest

from melora.backup import manifest as manifest_module
from melora.backup.database_dump import build_files_block
from melora.backup.file_copy import CopiedFiles, CopiedSet
from melora.backup.manifest import (
    MANIFEST_FILE_NAME,
    BackupManifest,
    DatabaseSection,
    KeyringSection,
    ManifestError,
    parse_manifest,
    read_manifest,
    write_manifest_atomically,
)


def _manifest() -> BackupManifest:
    return BackupManifest(
        instance_id="5b0f6c0e-0000-4000-8000-000000000001",
        started_at="2026-11-20T10:00:00Z",
        finished_at="2026-11-20T10:05:00Z",
        database=DatabaseSection(
            file="dump.pgcustom",
            format="pgcustom",
            sha256="ab" * 32,
            bytes=1234,
            alembic_revision="0076",
            journal_generation=7,
            pg_dump_version="17.2",
            server_version="17.1",
        ),
        keyring=KeyringSection(key_versions_required=(1, 2), digest_key_versions_required=(1,)),
    )


def test_serializes_future_chunks_as_null_and_keyring_as_sets() -> None:
    data = _manifest().to_dict()
    assert "files" in data and data["files"] is None
    assert "journal_export" in data and data["journal_export"] is None
    assert data["manifest_version"] == 1
    assert data["keyring"] == {"key_versions_required": [1, 2], "digest_key_versions_required": [1]}


def test_round_trip() -> None:
    original = _manifest()
    assert parse_manifest(original.to_json()) == original


def test_unknown_manifest_version_is_refused_before_anything_else() -> None:
    # Cuerpo basura aparte de la version: el error debe ser el de la version, no el de otro campo.
    with pytest.raises(ManifestError, match="manifest_version"):
        parse_manifest(json.dumps({"manifest_version": 2, "database": 5}))
    with pytest.raises(ManifestError, match="manifest_version"):
        parse_manifest(json.dumps({"database": {}}))
    with pytest.raises(ManifestError, match="manifest_version"):
        parse_manifest(json.dumps({"manifest_version": True}))


def test_absent_future_chunk_key_is_refused() -> None:
    data = _manifest().to_dict()
    del data["files"]
    with pytest.raises(ManifestError, match="files"):
        parse_manifest(json.dumps(data))


def test_scalar_keyring_is_refused() -> None:
    data = _manifest().to_dict()
    data["keyring"]["key_versions_required"] = 1
    with pytest.raises(ManifestError, match="lista"):
        parse_manifest(json.dumps(data))


@pytest.mark.parametrize("bad", ["/abs/dump", "C:\\abs\\dump", "../dump", "a/../../dump"])
def test_absolute_or_escaping_paths_are_refused(bad: str) -> None:
    data = _manifest().to_dict()
    data["database"]["file"] = bad
    with pytest.raises(ManifestError, match="relativa"):
        parse_manifest(json.dumps(data))


def test_not_json_is_refused() -> None:
    with pytest.raises(ManifestError):
        parse_manifest("{no")


def test_write_creates_readable_manifest_without_leftovers(tmp_path: Path) -> None:
    path = write_manifest_atomically(tmp_path, _manifest())
    assert path == tmp_path / MANIFEST_FILE_NAME
    assert read_manifest(path) == _manifest()
    assert [entry.name for entry in tmp_path.iterdir()] == [MANIFEST_FILE_NAME]


@pytest.mark.skipif(os.name == "nt", reason="Windows no modela los bits de modo POSIX")
def test_written_file_mode_is_0600(tmp_path: Path) -> None:
    path = write_manifest_atomically(tmp_path, _manifest())
    assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_temporary_is_created_exclusively_with_mode_0600_in_the_same_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Funciona tambien en Windows, donde los bits de modo no se pueden leer del fichero.
    real_open = os.open
    calls: list[tuple[Path, int, int]] = []

    def recording_open(path: Path, flags: int, mode: int = 0o777) -> int:
        if Path(path).parent == tmp_path:
            calls.append((Path(path), flags, mode))
        return real_open(path, flags, mode)

    monkeypatch.setattr(manifest_module.os, "open", recording_open)
    write_manifest_atomically(tmp_path, _manifest())
    assert len(calls) == 1
    _, flags, mode = calls[0]
    assert mode == 0o600
    assert flags & os.O_EXCL


def test_write_replaces_an_existing_manifest(tmp_path: Path) -> None:
    (tmp_path / MANIFEST_FILE_NAME).write_text("viejo", encoding="utf-8")
    write_manifest_atomically(tmp_path, _manifest())
    assert read_manifest(tmp_path / MANIFEST_FILE_NAME) == _manifest()


def test_failed_write_leaves_no_temporary_and_keeps_previous(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / MANIFEST_FILE_NAME).write_text("viejo", encoding="utf-8")

    def failing_replace(source: object, destination: object) -> None:
        raise OSError("disco lleno")

    monkeypatch.setattr(manifest_module.os, "replace", failing_replace)
    with pytest.raises(OSError, match="disco lleno"):
        write_manifest_atomically(tmp_path, _manifest())
    assert [entry.name for entry in tmp_path.iterdir()] == [MANIFEST_FILE_NAME]
    assert (tmp_path / MANIFEST_FILE_NAME).read_text(encoding="utf-8") == "viejo"


def test_directory_fsync_error_is_propagated_on_posix(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(manifest_module.os, "name", "posix")
    opened: list[object] = []

    def failing_open(path: object, flags: int, *args: object) -> int:
        if path == tmp_path:
            opened.append(path)
            raise OSError("fsync de directorio roto")
        return real_open(path, flags, *args)

    real_open = os.open
    monkeypatch.setattr(manifest_module.os, "open", failing_open)
    with pytest.raises(OSError, match="directorio roto"):
        write_manifest_atomically(tmp_path, _manifest())
    assert opened == [tmp_path]


def test_directory_fsync_is_skipped_on_windows(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(manifest_module.os, "name", "nt")
    real_open = os.open

    def guarded_open(path: object, flags: int, *args: object) -> int:
        assert path != tmp_path, "no debe abrir el directorio en Windows"
        return real_open(path, flags, *args)

    monkeypatch.setattr(manifest_module.os, "open", guarded_open)
    write_manifest_atomically(tmp_path, _manifest())


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="sin FIFO en esta plataforma")
def test_a_fifo_named_manifest_does_not_hang_the_reader(tmp_path: Path) -> None:
    import signal

    os.mkfifo(tmp_path / MANIFEST_FILE_NAME)

    def timed_out(*_args: object) -> None:
        raise TimeoutError("read_manifest se quedo bloqueado en la FIFO")

    previous = signal.signal(signal.SIGALRM, timed_out)
    signal.alarm(5)
    try:
        with pytest.raises(ManifestError, match="fichero corriente"):
            read_manifest(tmp_path / MANIFEST_FILE_NAME)
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, previous)


def test_a_manifest_over_the_cap_is_invalid(tmp_path: Path) -> None:
    (tmp_path / MANIFEST_FILE_NAME).write_bytes(b" " * (manifest_module.MANIFEST_READ_LIMIT + 1))
    with pytest.raises(ManifestError, match="tope"):
        read_manifest(tmp_path / MANIFEST_FILE_NAME)


def _manifest_with_files(files: dict) -> BackupManifest:
    return replace(_manifest(), files=files)


def _disaster_files_block() -> dict:
    """Escenario de desastre: volumen de medios vacio, asi que desaparece y falta TODO. 300 mil refs por lista."""
    refs = [f"audio/{index % 256:02x}/{index:08d}-pista-con-nombre-largo.opus" for index in range(300_000)]
    copied = CopiedFiles(
        media=CopiedSet(files=0, bytes=0, vanished=tuple(refs)),
        artwork=CopiedSet(files=0, bytes=0, vanished=tuple(refs)),
        avatars=CopiedSet(files=0, bytes=0, vanished=tuple(refs)),
    )
    return build_files_block(copied, refs)


def test_a_real_manifest_with_a_disaster_sized_files_block_is_written_and_read_back(tmp_path: Path) -> None:
    files = _disaster_files_block()
    path = write_manifest_atomically(tmp_path, _manifest_with_files(files))

    assert path.stat().st_size < manifest_module.MANIFEST_READ_LIMIT
    read_back = read_manifest(path)
    assert read_back.files["missing_available_assets_total"] == 300_000
    assert read_back.files["missing_available_assets_truncated"] is True
    assert len(read_back.files["missing_available_assets"]) < 300_000
    assert read_back.files["sets"]["media"]["vanished_total"] == 300_000


def test_writing_a_manifest_the_reader_would_refuse_fails_instead_of_producing_an_unrestorable_copy(
    tmp_path: Path,
) -> None:
    unbounded = {"missing_available_assets": [f"audio/{index:08d}.opus" for index in range(100_000)]}
    with pytest.raises(ManifestError, match="tope"):
        write_manifest_atomically(tmp_path, _manifest_with_files(unbounded))
    assert not (tmp_path / MANIFEST_FILE_NAME).exists()


def test_deep_nesting_is_a_manifest_error_not_a_recursion_error() -> None:
    with pytest.raises(ManifestError):
        parse_manifest("[" * 200_000)


def test_a_huge_integer_is_a_manifest_error_not_a_bare_value_error() -> None:
    text = '{"manifest_version": ' + "9" * 5000 + "}"
    with pytest.raises(ManifestError):
        parse_manifest(text)


@pytest.mark.parametrize("field", ["instance_id", "started_at", "finished_at"])
@pytest.mark.parametrize("hostile", ["\x1b[2J\x1b[Hfalso aviso", "uno\ndos", "a\rb", "x‮y", "x y", "x\x00y"])
def test_printed_fields_with_control_characters_are_refused(field: str, hostile: str) -> None:
    data = _manifest().to_dict()
    data[field] = hostile
    with pytest.raises(ManifestError, match="control"):
        parse_manifest(json.dumps(data))


@pytest.mark.parametrize("field", ["instance_id", "started_at", "finished_at"])
@pytest.mark.parametrize("hostile", ["\ud800evil", "a\udfffb"])
def test_printed_fields_with_lone_surrogates_are_refused(field: str, hostile: str) -> None:
    # Medido: pasaban el filtro de categorias y `print` lanzaba `UnicodeEncodeError` tras una restauracion terminada.
    data = _manifest().to_dict()
    data[field] = hostile
    with pytest.raises(ManifestError, match="UTF-8"):
        parse_manifest(json.dumps(data))


def test_a_planted_nested_version_gives_a_bounded_error_message() -> None:
    with pytest.raises(ManifestError) as caught:
        parse_manifest(json.dumps({"manifest_version": [[1] * 20_000]}))
    assert len(str(caught.value)) < 300


def test_printed_fields_over_the_length_limit_are_refused() -> None:
    data = _manifest().to_dict()
    data["instance_id"] = "a" * (manifest_module.MAX_STRING_LENGTH + 1)
    with pytest.raises(ManifestError, match="caracteres"):
        parse_manifest(json.dumps(data))
    data["instance_id"] = "a" * manifest_module.MAX_STRING_LENGTH
    assert parse_manifest(json.dumps(data)).instance_id == data["instance_id"]


def test_a_manifest_exactly_at_the_cap_is_read_not_refused_for_size(tmp_path: Path) -> None:
    body = _manifest().to_json().encode()
    padded = body + b" " * (manifest_module.MANIFEST_READ_LIMIT - len(body))
    (tmp_path / MANIFEST_FILE_NAME).write_bytes(padded)
    assert read_manifest(tmp_path / MANIFEST_FILE_NAME) == _manifest()


def test_a_missing_manifest_is_file_not_found(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        read_manifest(tmp_path / MANIFEST_FILE_NAME)


def test_a_non_utf8_manifest_is_invalid(tmp_path: Path) -> None:
    (tmp_path / MANIFEST_FILE_NAME).write_bytes(b"\xff\xfe{")
    with pytest.raises(ManifestError, match="UTF-8"):
        read_manifest(tmp_path / MANIFEST_FILE_NAME)
