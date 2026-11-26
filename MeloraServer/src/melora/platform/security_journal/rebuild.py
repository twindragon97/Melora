"""Reconstruccion del diario de seguridad desde el espejo de la base (M25 P9, ADR-0004 §8.7).

Caso: se pierde el volumen `instance`, la base esta intacta y NO se ha restaurado. El arranque falla cerrado (S4)
y el operador declara que la base no se restauro. Cada linea se recalcula byte a byte desde su fila del espejo
(`build_line_from_mirror_row`, la misma construccion que usa el vaciado y que ADR-0044 decision 7 punto 4 da por garantia).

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
    JournalAlreadyHasContent,
    build_line_from_mirror_row,
    write_new_journal,
)

logger = logging.getLogger(__name__)

_READ_APPENDED_ENTRIES_SQL = text(
    "SELECT generation, kind, subject_digest, digest_key_version, payload, at "
    "FROM security_journal_entry WHERE journaled_at IS NOT NULL ORDER BY generation ASC"
)


class JournalRebuildError(JournalReconciliationError):
    """Fallo cerrado de la reconstruccion: no se ha escrito nada. Sin datos de usuario."""


class JournalCheckpointMismatch(JournalRebuildError):
    """El punto de control firmado no cuadra con lo reconstruido. La orden la captura por TIPO, no por texto."""


@dataclass(frozen=True, slots=True)
class JournalRebuildResult:
    lines_rebuilt: int
    last_generation: int
    #: `USABLE` si hubo contraste; si no, por que no se pudo verificar (`ABSENT` o `UNVERIFIABLE`).
    checkpoint_state: CheckpointState
    #: Generacion que avala el punto de control; `None` si no hubo contraste. Puede ser menor que `last_generation`
    #: (legitimo): entonces solo se probo el prefijo hasta ella. Nunca mayor: eso ya lo rechaza `classify_checkpoint`
    #: como `TAIL_TRUNCATED` antes de llegar aqui.
    checkpoint_generation: int | None = None

    def __post_init__(self) -> None:
        # Un solo dato manda: «hubo contraste» y «hay generacion atestiguada» no pueden discrepar.
        if (self.checkpoint_state is CheckpointState.USABLE) != (self.checkpoint_generation is not None):
            raise ValueError("El resultado de la reconstruccion es incoherente: contraste y generacion atestiguada discrepan.")

    @property
    def checkpoint_verified(self) -> bool:
        """Derivado de la generacion atestiguada: hubo contraste si y solo si hay generacion."""
        return self.checkpoint_generation is not None


async def rebuild_journal_from_mirror(
    engine: AsyncEngine, journal_file: Path, keyring: Keyring, checkpoint_file: Path
) -> JournalRebuildResult:
    """Reconstruye `journal_file` entero desde el espejo; lo contrasta con el punto de control si lo hay.

    El fichero no puede existir con contenido: esta orden es para un diario PERDIDO, no para repararlo.
    Lanza `JournalRebuildError` sin haber escrito nada, salvo fallo de E/S, que deshace lo escrito.
    """
    require_journal_is_lost(journal_file)
    async with engine.connect() as connection:
        state = await read_mirror_state_on(connection)
        rows = (await connection.execute(_READ_APPENDED_ENTRIES_SQL)).all()
        await connection.rollback()
    return rebuild_journal_from_rows(state, rows, journal_file, keyring, checkpoint_file)


def rebuild_journal_from_rows(
    state: MirrorState, rows: Sequence[Any], journal_file: Path, keyring: Keyring, checkpoint_file: Path
) -> JournalRebuildResult:
    """Nucleo sincrono: `rows` son las filas anexadas del espejo en orden de generacion."""
    require_journal_is_lost(journal_file)
    lines, last_hash_by_generation = _reconstruct(state, rows)
    last_generation = len(lines)
    reading = read_checkpoint(checkpoint_file, keyring, state.instance_id)
    attested_generation: int | None = None
    if reading.state is CheckpointState.USABLE:
        assert reading.generation is not None and reading.sha256 is not None
        verdict = classify_checkpoint(
            checkpoint_generation=reading.generation,
            checkpoint_sha256=reading.sha256,
            last_file_generation=last_generation,
            sha256_at_checkpoint_generation=last_hash_by_generation.get(reading.generation),
        )
        if verdict is not CheckpointVerdict.CORRECT:
            raise JournalCheckpointMismatch(
                f"El diario reconstruido no cuadra con el punto de control firmado ({verdict.value}: el punto de "
                f"control atestigua la generacion {reading.generation} y lo reconstruido llega a la "
                f"{last_generation}); o la reconstruccion o el espejo no son fiables. No se escribe nada."
            )
        attested_generation = reading.generation
    else:
        logger.error(
            "security_journal.rebuild_checkpoint_not_verified state=%s reason=%s lines=%d",
            reading.state.value, reading.reason.value if reading.reason is not None else "none", last_generation,
        )
    try:
        write_new_journal(journal_file, lines)
    except JournalAlreadyHasContent as error:
        raise JournalRebuildError(
            f"El diario de seguridad {journal_file} aparecio mientras se reconstruia; no se sobrescribe."
        ) from error
    return JournalRebuildResult(last_generation, last_generation, reading.state, attested_generation)


def _reconstruct(state: MirrorState, rows: Sequence[Any]) -> tuple[list[str], dict[int, str]]:
    if not rows:
        raise JournalRebuildError("El espejo no tiene ninguna entrada anexada que reconstruir; no se escribe nada.")
    lines: list[str] = []
    hash_by_generation: dict[int, str] = {}
    previous_hash = GENESIS_PREV
    for entry in rows:
        try:
            line, previous_hash = build_line_from_mirror_row(entry, state.instance_id, previous_hash)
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


def require_journal_is_lost(journal_file: Path) -> None:
    """Publica porque la orden la corre ANTES de preguntar; el motor la repite bajo el cerrojo, que es la autoritativa."""
    if journal_file.exists() and journal_file.stat().st_size > 0:
        raise JournalRebuildError(
            f"El diario de seguridad {journal_file} ya existe y no esta vacio; esta orden solo reconstruye uno "
            "perdido y no sobrescribe un diario vivo."
        )


