"""Exportacion del diario de seguridad a una copia de seguridad (M25 P2d-1).

Solo LEE el diario vivo y COPIA: no lo vacia ni escribe checkpoint. Vive en este paquete porque la prueba de
escritor unico prohibe nombrar `journal.jsonl` fuera de el.
"""

from __future__ import annotations

import hashlib
import os
import shutil
from dataclasses import dataclass
from pathlib import Path

from melora.backup.errors import BackupError
from melora.platform.keyring import Keyring
from melora.platform.safe_read import NotARegularFileError, open_regular_file_descriptor
from melora.platform.security_journal.checkpoint import checkpoint_mac
from melora.platform.security_journal.format import JournalFormatError, validate_chain
from melora.platform.security_journal.writer import (
    JOURNAL_FILE_NAME,
    JournalUnavailable,
    _ExclusiveFileLock,
    journal_path,
)

_EXPORTED_FILE_MODE = 0o600
_O_BINARY = getattr(os, "O_BINARY", 0)


@dataclass(frozen=True, slots=True)
class JournalExport:
    """El bloque `journal_export` del manifiesto (docs/specifications/m25-backup.md)."""

    file: str
    sha256: str
    lines: int
    last_generation: int
    last_sha256: str
    key_version: int
    mac: str


def export_journal(
    journal_directory: Path, partial_directory: Path, keyring: Keyring, instance_id: str
) -> JournalExport:
    """Copia el diario a `partial_directory`, valida su cadena y devuelve el bloque firmado.

    Fail closed: diario ausente, vacio o con la cadena rota lanzan `BackupError`. La copia se hace con el
    bloqueo del diario tomado, para no llevarse una linea a medias de un escritor.
    """
    source_file = journal_path(journal_directory)
    destination = partial_directory / JOURNAL_FILE_NAME
    try:
        sha256 = _copy_under_lock(source_file, destination)
    except FileNotFoundError as error:
        raise BackupError("no hay diario de seguridad que exportar") from error
    except (OSError, JournalUnavailable, NotARegularFileError) as error:
        raise BackupError(f"no se pudo copiar el diario de seguridad: {error}") from error

    lines = destination.read_bytes().decode("utf-8").splitlines()
    if not lines:
        raise BackupError("el diario de seguridad esta vacio")
    try:
        last_generation, last_sha256 = validate_chain(lines)
    except JournalFormatError as error:
        raise BackupError(f"la cadena del diario de seguridad no es valida: {error}") from error

    key_version = keyring.active_version
    return JournalExport(
        file=JOURNAL_FILE_NAME,
        sha256=sha256,
        lines=len(lines),
        last_generation=last_generation,
        last_sha256=last_sha256,
        key_version=key_version,
        mac=checkpoint_mac(keyring, last_generation, last_sha256, key_version, instance_id),
    )


def _copy_under_lock(source_file: Path, destination: Path) -> str:
    """Copia con modo 0600 (sin heredar el del origen) y devuelve el sha256 del fichero copiado."""
    source = open_regular_file_descriptor(source_file)
    try:
        lock = _ExclusiveFileLock(source)
        lock.acquire()
        try:
            target = os.open(
                destination, os.O_WRONLY | os.O_CREAT | os.O_EXCL | _O_BINARY, _EXPORTED_FILE_MODE
            )
            with os.fdopen(source, "rb", closefd=False) as reader, os.fdopen(target, "wb") as writer:
                shutil.copyfileobj(reader, writer)
                writer.flush()
                os.fsync(writer.fileno())
        finally:
            lock.release()
    finally:
        os.close(source)
    return hashlib.sha256(destination.read_bytes()).hexdigest()
