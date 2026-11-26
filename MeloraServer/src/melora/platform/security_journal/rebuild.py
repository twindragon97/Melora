"""Reconstruccion del diario de seguridad desde el espejo de la base (M25 P9, ADR-0004 §8.7).

Caso: se pierde el volumen `instance`, la base esta intacta y NO se ha restaurado. El arranque falla cerrado (S4)
y el operador declara que la base no se restauro. Cada linea se recalcula byte a byte desde su fila del espejo
(`_build_pending_line`, la misma construccion que usa el vaciado y que ADR-0044 decision 7 punto 4 da por garantia).

Por que no es `reconcile.append_missing_tombstones`: ese camino parte de `read_journal_fields`, que falla cerrado si el
fichero falta o esta vacio, y aqui el fichero falta por definicion.

El punto de control vive en el volumen `keyring`, que sobrevive a este escenario. Si existe y es usable se CONTRASTA
con lo reconstruido y es fallo cerrado si no cuadra (o la reconstruccion esta mal o el espejo se manipulo); no se
escribe nada. Si falta o es inverificable se reconstruye igual y el resultado lo dice (ADR-0044 decision 8).
Esta pieza no escribe ni mueve el punto de control.

Solo se reconstruyen las filas con `journaled_at`: las pendientes las anexa el vaciado normal despues. Un punto de
control por delante de la ultima fila anexada (vaciado interrumpido entre escribir y marcar) falla cerrado como
`TAIL_TRUNCATED`; es el lado seguro.

Ningun mensaje ni registro lleva `subject_digest` ni seudonimos: solo recuentos y generaciones.
"""

from __future__ import annotations

import logging
import os
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from melora.platform.keyring import Keyring
from melora.platform.security_journal.checkpoint import (
    CheckpointState,
    CheckpointVerdict,
    classify_checkpoint,
    read_checkpoint,
)
from melora.platform.security_journal.format import GENESIS_PREV, JournalFormatError, validate_chain
from melora.platform.security_journal.reconcile import JournalReconciliationError
from melora.platform.security_journal.startup import MirrorState, read_mirror_state_on
from melora.platform.security_journal.writer import (
    _O_BINARY,
    _ExclusiveFileLock,
    _build_pending_line,
    _write_fully,
)

logger = logging.getLogger(__name__)

_READ_APPENDED_ENTRIES_SQL = text(
    "SELECT generation, kind, subject_digest, digest_key_version, payload, at "
    "FROM security_journal_entry WHERE journaled_at IS NOT NULL ORDER BY generation ASC"
)


class JournalRebuildError(JournalReconciliationError):
    """Fallo cerrado de la reconstruccion: no se ha escrito nada. Sin datos de usuario."""


@dataclass(frozen=True, slots=True)
class JournalRebuildResult:
    lines_rebuilt: int
    last_generation: int
    #: `True` solo si habia un punto de control usable y su hash coincide con la linea reconstruida.
    checkpoint_verified: bool
    #: Por que no se pudo verificar cuando `checkpoint_verified` es `False` (`ABSENT` o `UNVERIFIABLE`).
    checkpoint_state: CheckpointState


async def rebuild_journal_from_mirror(
    engine: AsyncEngine, journal_file: Path, keyring: Keyring, checkpoint_file: Path
) -> JournalRebuildResult:
    """Reconstruye `journal_file` entero desde el espejo; lo contrasta con el punto de control si lo hay.

    El fichero no puede existir con contenido: esta orden es para un diario PERDIDO, no para repararlo.
    Lanza `JournalRebuildError` sin haber escrito nada, salvo fallo de E/S, que deshace lo escrito.
    """
    _require_journal_is_lost(journal_file)
    async with engine.connect() as connection:
        state = await read_mirror_state_on(connection)
        rows = (await connection.execute(_READ_APPENDED_ENTRIES_SQL)).all()
        await connection.rollback()
    return rebuild_journal_from_rows(state, rows, journal_file, keyring, checkpoint_file)


def rebuild_journal_from_rows(
    state: MirrorState, rows: Sequence[Any], journal_file: Path, keyring: Keyring, checkpoint_file: Path
) -> JournalRebuildResult:
    """Nucleo sincrono: `rows` son las filas anexadas del espejo en orden de generacion."""
    _require_journal_is_lost(journal_file)
    lines, last_hash_by_generation = _reconstruct(state, rows)
    last_generation = len(lines)
    reading = read_checkpoint(checkpoint_file, keyring, state.instance_id)
    verified = False
    if reading.state is CheckpointState.USABLE:
        assert reading.generation is not None and reading.sha256 is not None
        verdict = classify_checkpoint(
            checkpoint_generation=reading.generation,
            checkpoint_sha256=reading.sha256,
            last_file_generation=last_generation,
            sha256_at_checkpoint_generation=last_hash_by_generation.get(reading.generation),
        )
        if verdict is not CheckpointVerdict.CORRECT:
            raise JournalRebuildError(
                f"El diario reconstruido no cuadra con el punto de control firmado ({verdict.value}: el punto de "
                f"control atestigua la generacion {reading.generation} y lo reconstruido llega a la "
                f"{last_generation}); o la reconstruccion o el espejo no son fiables. No se escribe nada."
            )
        verified = True
    else:
        logger.error(
            "security_journal.rebuild_checkpoint_not_verified state=%s reason=%s lines=%d",
            reading.state.value, reading.reason.value if reading.reason is not None else "none", last_generation,
        )
    _write_new_journal(journal_file, lines)
    return JournalRebuildResult(last_generation, last_generation, verified, reading.state)


def _reconstruct(state: MirrorState, rows: Sequence[Any]) -> tuple[list[str], dict[int, str]]:
    if not rows:
        raise JournalRebuildError("El espejo no tiene ninguna entrada anexada que reconstruir; no se escribe nada.")
    lines: list[str] = []
    hash_by_generation: dict[int, str] = {}
    previous_hash = GENESIS_PREV
    for entry in rows:
        try:
            line, previous_hash = _build_pending_line(entry, state.instance_id, previous_hash)
        except (JournalFormatError, ValueError, TypeError) as error:
            raise JournalRebuildError(
                f"Una entrada del espejo (generacion {entry.generation}) no produce una linea valida "
                f"({type(error).__name__}); no se escribe nada."
            ) from error
        lines.append(line)
        hash_by_generation[int(entry.generation)] = previous_hash
    try:
        last_generation, _ = validate_chain(lines)
    except JournalFormatError as error:
        raise JournalRebuildError(f"La cadena reconstruida no es valida ({error}); no se escribe nada.") from error
    if state.max_journaled_generation != last_generation:
        raise JournalRebuildError(
            f"El espejo dice que se anexo hasta la generacion {state.max_journaled_generation} y se reconstruye "
            f"hasta la {last_generation}; no se escribe nada."
        )
    return lines, hash_by_generation


def _require_journal_is_lost(journal_file: Path) -> None:
    if journal_file.exists() and journal_file.stat().st_size > 0:
        raise JournalRebuildError(
            f"El diario de seguridad {journal_file} ya existe y no esta vacio; esta orden solo reconstruye uno "
            "perdido y no sobrescribe un diario vivo."
        )


def _write_new_journal(journal_file: Path, lines: Sequence[str]) -> None:
    """Crea el fichero bajo el cerrojo exclusivo, lo escribe entero y lo sincroniza; si falla lo deja como estaba.

    `append_lines_to_journal` exige que el fichero exista, asi que aqui se crea. Se vuelve a comprobar que esta
    vacio ya con el cerrojo puesto (otro proceso pudo crearlo entre la primera comprobacion y esta).
    """
    existed = journal_file.exists()
    journal_file.parent.mkdir(parents=True, exist_ok=True)
    descriptor = os.open(journal_file, os.O_RDWR | os.O_CREAT | _O_BINARY, 0o600)
    lock = _ExclusiveFileLock(descriptor)
    failed = False
    try:
        try:
            lock.acquire()
        except BaseException:
            failed = True
            raise
        try:
            if os.fstat(descriptor).st_size > 0:
                # Es de otro: ni se toca ni se borra.
                raise JournalRebuildError(
                    f"El diario de seguridad {journal_file} aparecio mientras se reconstruia; no se sobrescribe."
                )
            try:
                _write_fully(descriptor, ("\n".join(lines) + "\n").encode("utf-8"))
                os.fsync(descriptor)
            except BaseException:
                failed = True
                os.ftruncate(descriptor, 0)
                raise
        finally:
            lock.release()
    finally:
        lock.cancel()
        os.close(descriptor)
        if failed and not existed:
            try:
                journal_file.unlink()
            except OSError:
                logger.error("security_journal.rebuild_cleanup_failed path=%s", journal_file)
