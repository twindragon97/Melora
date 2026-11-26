"""Reconstruccion del diario de seguridad desde el espejo de la base (M25 P9, ADR-0004 §8.7).

Caso: se pierde el volumen `instance`, la base esta intacta y NO se ha restaurado. El arranque falla cerrado (S4)
y el operador declara que la base no se restauro. Cada linea se recalcula byte a byte desde su fila del espejo
(`build_line_from_mirror_row`, la misma construccion que usa el vaciado y que ADR-0044 decision 7 punto 4 da por garantia).

Por que no es `reconcile.append_missing_tombstones`: ese camino parte de `read_journal_fields`, que falla cerrado si el
fichero falta o esta vacio, y aqui el fichero falta por definicion.

El punto de control vive en el volumen `keyring`, que sobrevive a este escenario. Si existe y es usable se CONTRASTA
con lo reconstruido y es fallo cerrado si no cuadra (o la reconstruccion esta mal o el espejo se manipulo); no se
escribe nada. Si falta o es inverificable se reconstruye igual y el resultado lo dice (ADR-0044 decision 8).
Solo con `database_was_restored` (la base SI se restauro: los borrados posteriores al volcado son incognoscibles) y
un punto de control por delante (`TAIL_TRUNCATED`) se aparta ese punto de control y se resiembra; si no, no se toca.

Solo se reconstruyen las filas con `journaled_at`: las pendientes las anexa el vaciado normal despues. Un punto de
control por delante de la ultima fila anexada (vaciado interrumpido entre escribir y marcar) falla cerrado como
`TAIL_TRUNCATED`; es el lado seguro.

Ningun mensaje ni registro lleva `subject_digest` ni seudonimos: solo recuentos y generaciones.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from melora.platform.keyring import Keyring
from melora.platform.security_journal.checkpoint import (
    CheckpointState,
    CheckpointVerdict,
    classify_checkpoint,
    incomplete_set_aside_refusal,
    read_checkpoint,
    restore_superseded_checkpoint,
    set_aside_superseded_checkpoint,
    superseded_checkpoint_names,
    write_checkpoint,
)
from melora.platform.security_journal.format import GENESIS_PREV, JournalFormatError, validate_chain
from melora.platform.security_journal.reconcile import JournalReconciliationError
from melora.platform.security_journal.startup import MirrorState, read_mirror_state_on
from melora.platform.security_journal.writer import (
    JournalAlreadyHasContent,
    JournalWrittenButNotClosed,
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


class JournalRebuildRestoreFailed(JournalRebuildError):
    """El diario no se escribio, pero el punto de control YA estaba apartado y no se pudo devolver: queda trabajo
    manual. Es la unica subclase en la que SI se toco algo."""


@dataclass(frozen=True, slots=True)
class JournalRebuildResult:
    lines_rebuilt: int
    last_generation: int
    #: `USABLE` si hubo contraste; si no, por que no se pudo verificar (`ABSENT` o `UNVERIFIABLE`).
    checkpoint_state: CheckpointState
    #: Generacion que avala el punto de control; `None` si no hubo contraste. Puede ser menor que `last_generation`
    #: (legitimo): entonces solo se probo el prefijo hasta ella. Nunca mayor: eso ya lo rechaza `classify_checkpoint`
    #: como `TAIL_TRUNCATED` antes de llegar aqui, salvo con `database_was_restored`: entonces, si
    #: `checkpoint_set_aside`, va POR DELANTE y ya no es el vigente.
    checkpoint_generation: int | None = None
    #: `True` si se aparto un punto de control por delante (`database_was_restored`) y se intento resembrar.
    checkpoint_set_aside: bool = False
    #: N: registros que el diario perdido tenia y el espejo restaurado no, o sea los borrados perdidos con la
    #: restauracion. SUELO, no recuento: el punto de control puede ir legitimamente por detras del diario real. Cuenta
    #: registros de CUALQUIER clase, no cuentas de usuario. 0 si no hubo perdida.
    records_lost: int = 0
    #: `False` solo si se aparto el viejo y la resiembra fallo: el diario esta bien, el punto de control quedo ausente
    #: (no niega el arranque) y lo repondra el vaciado siguiente.
    checkpoint_reseeded: bool = True

    def __post_init__(self) -> None:
        # Un solo dato manda: «hubo contraste» y «hay generacion atestiguada» no pueden discrepar.
        if (self.checkpoint_state is CheckpointState.USABLE) != (self.checkpoint_generation is not None):
            raise ValueError("El resultado de la reconstruccion es incoherente: contraste y generacion atestiguada discrepan.")
        if self.records_lost < 0 or (self.records_lost > 0) != self.checkpoint_set_aside:
            raise ValueError("El resultado de la reconstruccion es incoherente: perdida y apartado discrepan.")
        if self.checkpoint_set_aside:
            if self.checkpoint_generation != self.last_generation + self.records_lost:
                raise ValueError("El resultado de la reconstruccion es incoherente: la perdida no es la distancia al punto de control.")
        elif self.checkpoint_generation is not None and self.checkpoint_generation > self.last_generation:
            raise ValueError("El resultado de la reconstruccion es incoherente: punto de control por delante sin apartar.")
        if not self.checkpoint_reseeded and not self.checkpoint_set_aside:
            raise ValueError("El resultado de la reconstruccion es incoherente: resiembra fallida sin apartado.")

    @property
    def checkpoint_verified(self) -> bool:
        """Derivado de la generacion atestiguada: hubo contraste si y solo si hay generacion."""
        return self.checkpoint_generation is not None


class JournalRebuiltRestoreStateNotLeft(JournalReconciliationError):
    """YA NO LO LANZA NADIE (M25 P9: `pending` se deja ANTES del diario, ver `_leave_restore_pending`); se conserva
    porque `cli.py` aun lo captura y esta pieza no toca `cli.py`: retirar ese `except` y esta clase es trabajo pendiente.

    Significaba: el diario SI se escribio, pero no se pudo dejar el estado de restauracion pendiente: la compuerta puede abrir
    y NINGUNA reconciliacion revocaria las sesiones. Trabajo manual del operador. No es `JournalRebuildError`: aquella
    clase significa «no se escribio nada» y la orden la trata como repetible."""

    def __init__(self, result: JournalRebuildResult, cause_name: str) -> None:
        super().__init__(f"No se pudo dejar la restauracion pendiente ({cause_name}).")
        self.result = result


@dataclass(frozen=True, slots=True)
class JournalRebuildValidation:
    """Lo que decide la validacion, y lo unico que el camino que escribe usa para decidir. Sin efectos."""

    last_generation: int
    #: `USABLE` si hubo contraste; si no, por que no se pudo verificar (`ABSENT` o `UNVERIFIABLE`).
    checkpoint_state: CheckpointState
    #: Generacion del punto de control usable; `None` si no lo era. Mayor que `last_generation` si `records_lost > 0`.
    checkpoint_generation: int | None
    #: N: suelo de registros que el diario perdido tenia y el espejo restaurado no; 0 si no hay perdida.
    records_lost: int
    #: Motivo por el que el punto de control no es usable (`"none"` si lo era). Solo para el registro del que escribe.
    checkpoint_reason: str = "none"
    #: Lo reconstruido, para que quien escribe NO lo recalcule. `repr=False`: llevan seudonimos de sujeto.
    lines: tuple[str, ...] = field(default=(), repr=False, compare=False)
    sha256_by_generation: Mapping[int, str] = field(default_factory=dict, repr=False, compare=False)


async def _read_mirror(engine: AsyncEngine, journal_file: Path) -> tuple[MirrorState, Sequence[Any]]:
    require_journal_is_lost(journal_file)
    async with engine.connect() as connection:
        state = await read_mirror_state_on(connection)
        rows = (await connection.execute(_READ_APPENDED_ENTRIES_SQL)).all()
        await connection.rollback()
    return state, rows


async def validate_journal_rebuild_from_mirror(
    engine: AsyncEngine,
    journal_file: Path,
    keyring: Keyring,
    checkpoint_file: Path,
    *,
    database_was_restored: bool,
) -> JournalRebuildValidation:
    """Como `rebuild_journal_from_mirror` pero SOLO valida: no aparta, no escribe diario ni punto de control."""
    state, rows = await _read_mirror(engine, journal_file)
    return validate_journal_rebuild_from_rows(
        state, rows, journal_file, keyring, checkpoint_file, database_was_restored=database_was_restored
    )


def validate_journal_rebuild_from_rows(
    state: MirrorState,
    rows: Sequence[Any],
    journal_file: Path,
    keyring: Keyring,
    checkpoint_file: Path,
    *,
    database_was_restored: bool,
) -> JournalRebuildValidation:
    """UNICO sitio que comprueba la reconstruccion y calcula N. Solo lee; `rebuild_journal_from_rows` lo llama.

    Con `database_was_restored=False` un punto de control por delante rechaza, igual que al escribir: para ENSENAR N
    antes de que el operador declare, la consola lo llama con la bandera puesta.
    """
    require_journal_is_lost(journal_file)
    lines, last_hash_by_generation = _reconstruct(state, rows)
    last_generation = len(lines)
    reading = read_checkpoint(checkpoint_file, keyring, state.instance_id)
    try:
        refusal = incomplete_set_aside_refusal(checkpoint_file, reading.state)
    except OSError as error:
        raise JournalRebuildError(
            f"No se pudo comprobar si hay un punto de control apartado ({type(error).__name__}); no se escribe nada."
        ) from error
    if refusal is not None:
        raise JournalRebuildError(refusal)
    attested_generation: int | None = None
    records_lost = 0
    if reading.state is CheckpointState.USABLE:
        assert reading.generation is not None and reading.sha256 is not None
        verdict = classify_checkpoint(
            checkpoint_generation=reading.generation,
            checkpoint_sha256=reading.sha256,
            last_file_generation=last_generation,
            sha256_at_checkpoint_generation=last_hash_by_generation.get(reading.generation),
        )
        accepted_loss = database_was_restored and verdict is CheckpointVerdict.TAIL_TRUNCATED
        if verdict is not CheckpointVerdict.CORRECT and not accepted_loss:
            raise JournalCheckpointMismatch(
                f"El diario reconstruido no cuadra con el punto de control firmado ({verdict.value}: el punto de "
                f"control atestigua la generacion {reading.generation} y lo reconstruido llega a la "
                f"{last_generation}); o la reconstruccion o el espejo no son fiables. No se escribe nada."
            )
        attested_generation = reading.generation
        if accepted_loss:
            records_lost = reading.generation - last_generation
    return JournalRebuildValidation(
        last_generation=last_generation,
        checkpoint_state=reading.state,
        checkpoint_generation=attested_generation,
        records_lost=records_lost,
        checkpoint_reason=reading.reason.value if reading.reason is not None else "none",
        lines=tuple(lines),
        sha256_by_generation=last_hash_by_generation,
    )


async def rebuild_journal_from_mirror(
    engine: AsyncEngine,
    journal_file: Path,
    keyring: Keyring,
    checkpoint_file: Path,
    *,
    database_was_restored: bool = False,
) -> JournalRebuildResult:
    """Reconstruye `journal_file` entero desde el espejo; lo contrasta con el punto de control si lo hay.

    El fichero no puede existir con contenido: esta orden es para un diario PERDIDO, no para repararlo.
    Lanza `JournalRebuildError` sin haber escrito nada, salvo fallo de E/S, que deshace lo escrito.
    """
    state, rows = await _read_mirror(engine, journal_file)
    if database_was_restored:
        # Validar primero: un rechazo no debe dejar la compuerta cerrada. Despues, `pending` ANTES de escribir.
        validate_journal_rebuild_from_rows(
            state, rows, journal_file, keyring, checkpoint_file, database_was_restored=True
        )
        await _leave_restore_pending(engine)
    return rebuild_journal_from_rows(
        state, rows, journal_file, keyring, checkpoint_file, database_was_restored=database_was_restored
    )


# Solo desde `idle`: un estado ya sin cerrar (`pending`/`running`/`failed`) cierra la compuerta por si solo y no hay que
# pisarlo (pisar un `running` rompe el reclamo de una reconciliacion viva). La migracion 0077 ya admite `pending`.
_LEAVE_RESTORE_PENDING_SQL = text(
    "UPDATE restore_reconciliation SET state = 'pending' WHERE id = 1 AND state = 'idle'"
)


async def _leave_restore_pending(engine: AsyncEngine) -> None:
    """Con la base declarada restaurada, deja la compuerta CERRADA para que el arranque de `api` reconcilie y revoque.

    Sin esto, la compuerta abre (ninguna senal: S1 vive en el volumen perdido, S2 no puede disparar tras reconstruir,
    S3 nace `idle`) y las sesiones y refrescos de las cuentas que esta orden resucita sobreviven.

    ORDEN: va ANTES de escribir el diario, y es el CONTRARIO del apartado del punto de control (que va despues de
    validar y se revierte si el diario no se escribe). No es incoherencia, es el coste de cada exceso:
    - Un punto de control apartado de MAS niega el arranque (`TAIL_TRUNCATED`): por eso se revierte.
    - Un `pending` de MAS no quita nada: con el diario ausente el arranque ya se niega por su propia comprobacion, asi
      que no hay servicio que perder; repetir CON la bandera no lee el estado y el `UPDATE` es no-op desde `pending`; y
      si el operador acaba importando una exportacion, ese `pending` hace reconciliar y revocar, que es el lado seguro.
    - Un `pending` de MENOS es el agujero: si el diario se escribe y el `UPDATE` no llega (`JournalWrittenButNotClosed`,
      Ctrl-C tras el `fsync`, SIGKILL o corte de luz entre el `fsync` y el commit) la compuerta abre sin revocar nada, y
      repetir esta orden esta vedado porque exige el diario perdido. Escribir despues no deja cerrar esa ventana.
    No lo «arregleis» de vuelta a despues del diario. Un fallo aqui aborta ANTES de escribir nada y es repetible.
    """
    async with engine.begin() as connection:
        await connection.execute(_LEAVE_RESTORE_PENDING_SQL)


def rebuild_journal_from_rows(
    state: MirrorState,
    rows: Sequence[Any],
    journal_file: Path,
    keyring: Keyring,
    checkpoint_file: Path,
    *,
    database_was_restored: bool = False,
) -> JournalRebuildResult:
    """Nucleo sincrono: `rows` son las filas anexadas del espejo en orden de generacion.

    `database_was_restored` es la declaracion INVERSA de la reconstruccion normal: «la base SI se restauro y acepto que
    los borrados posteriores al volcado son incognoscibles». Por omision no acepta nada. Con ella y un punto de
    control POR DELANTE de lo reconstruido (`TAIL_TRUNCATED`: el volcado restaurado llega menos lejos que el diario
    perdido) se aparta ese punto de control (`set_aside_superseded_checkpoint`, que lanza), se escribe el diario y se
    resiembra el punto de control con la cola reconstruida, para que el arranque diga `CORRECT`. Se REVIERTE el apartado
    si el diario no llego a escribirse: sin revertir, el segundo intento entraria por «punto de control ausente» y no
    contrastaria nada. `TAIL_REPLACED` y `LINE_MISSING` fallan cerrado con la declaracion: reconoce que FALTA cola, no
    que el contenido se contradiga.
    """
    validation = validate_journal_rebuild_from_rows(
        state, rows, journal_file, keyring, checkpoint_file, database_was_restored=database_was_restored
    )
    lines = validation.lines
    last_generation = validation.last_generation
    last_hash_by_generation = validation.sha256_by_generation
    attested_generation = validation.checkpoint_generation
    records_lost = validation.records_lost
    if validation.checkpoint_state is not CheckpointState.USABLE:
        logger.error(
            "security_journal.rebuild_checkpoint_not_verified state=%s reason=%s lines=%d",
            validation.checkpoint_state.value, validation.checkpoint_reason, last_generation,
        )
    superseded = records_lost > 0
    set_aside_path: Path | None = None
    if superseded:
        assert attested_generation is not None
        # ANTES de escribir: si el apartado falla no se gasta nada. Una interrupcion DENTRO del apartado, tras el
        # `os.replace` y antes de que la funcion retorne, deja `set_aside_path` en `None` aunque el renombrado ya
        # ocurrio: se pregunta al DIRECTORIO, el unico testigo que no depende de en que linea cayo.
        try:
            previous_set_asides = superseded_checkpoint_names(checkpoint_file, attested_generation)
        except OSError as error:
            raise JournalRebuildError(
                f"No se pudo comprobar los apartados previos del punto de control ({type(error).__name__}); "
                "no se escribe nada."
            ) from error
        try:
            set_aside_path = set_aside_superseded_checkpoint(checkpoint_file, attested_generation)
        except OSError as error:
            raise JournalRebuildError(
                f"No se pudo apartar el punto de control que va por delante de lo reconstruido "
                f"({type(error).__name__}); no se escribe nada."
            ) from error
        except BaseException:
            _restore_appeared_set_aside(checkpoint_file, attested_generation, previous_set_asides)
            raise
    try:
        write_new_journal(journal_file, list(lines))
    except JournalWrittenButNotClosed:
        # El diario ESTA escrito y entero: revertir dejaria un punto de control por delante de un diario bueno y el
        # arranque se negaria (`TAIL_TRUNCATED`).
        raise
    except JournalAlreadyHasContent as error:
        _restore_checkpoint_or_raise(checkpoint_file, set_aside_path, error)
        raise JournalRebuildError(
            f"El diario de seguridad {journal_file} aparecio mientras se reconstruia; no se sobrescribe."
        ) from error
    except OSError as error:
        _restore_checkpoint_or_raise(checkpoint_file, set_aside_path, error)
        raise
    except BaseException:
        # Interrupcion cruda: puede llegar antes o despues del `fsync`, asi que decide el contenido del fichero.
        if set_aside_path is not None and not _journal_has_content(journal_file):
            _restore_checkpoint_or_log(checkpoint_file, set_aside_path)
        raise
    checkpoint_reseeded = True
    if superseded:
        try:
            write_checkpoint(
                checkpoint_file,
                keyring,
                last_generation,
                last_hash_by_generation[last_generation],
                state.instance_id,
                sha256_at_generation=last_hash_by_generation.get,
                contrasted_after=0,
            )
            # `write_checkpoint` tiene retornos silenciosos que no escriben y no lanzan: que no lanzara no prueba que
            # escribiera. Se relee y se exige que atestigue la cola; si no, el arranque se negaria con el diario ya
            # escrito.
            reread = read_checkpoint(checkpoint_file, keyring, state.instance_id)
            expected_tail = (CheckpointState.USABLE, last_generation, last_hash_by_generation[last_generation])
            if (reread.state, reread.generation, reread.sha256) != expected_tail:
                checkpoint_reseeded = False
                logger.error(
                    "security_journal.checkpoint_reseed_not_attesting_tail state=%s last_generation=%d",
                    reread.state.value, last_generation,
                )
        except OSError as error:
            # El diario ya esta escrito y entero y un punto de control AUSENTE no niega el arranque: no es un fallo.
            checkpoint_reseeded = False
            logger.error(
                "security_journal.checkpoint_reseed_failed_after_rebuild error=%s last_generation=%d",
                type(error).__name__, last_generation,
            )
    return JournalRebuildResult(
        last_generation,
        last_generation,
        validation.checkpoint_state,
        attested_generation,
        checkpoint_set_aside=superseded,
        records_lost=records_lost,
        checkpoint_reseeded=checkpoint_reseeded,
    )


def _restore_appeared_set_aside(checkpoint_file: Path, attested_generation: int, previous: set[str]) -> None:
    """Tras una interrupcion dentro del apartado: devuelve el que aparecio. No enmascara la interrupcion.

    Si ni siquiera se puede listar el directorio, no hay testigo: se registra y el detector de apartados incompletos
    lo pillara en el intento siguiente.
    """
    try:
        appeared = superseded_checkpoint_names(checkpoint_file, attested_generation) - previous
    except OSError as error:
        logger.error(
            "security_journal.set_aside_listing_failed_after_interruption error=%s", type(error).__name__
        )
        return
    if len(appeared) == 1:
        _restore_checkpoint_or_log(checkpoint_file, checkpoint_file.with_name(next(iter(appeared))))


def _journal_has_content(journal_file: Path) -> bool:
    """Solo tras una interrupcion: `write_new_journal` trunca a 0 antes de relanzar un fallo anterior al `fsync`."""
    try:
        return journal_file.stat().st_size > 0
    except OSError:
        return False


def _restore_checkpoint_or_raise(checkpoint_file: Path, set_aside_path: Path | None, cause: BaseException) -> None:
    if set_aside_path is None:
        return
    try:
        restore_superseded_checkpoint(set_aside_path, checkpoint_file)
    except OSError as restore_error:
        logger.error(
            "security_journal.checkpoint_restore_failed preserved_as=%s error=%s",
            set_aside_path.name, type(restore_error).__name__,
        )
        raise JournalRebuildRestoreFailed(
            f"El diario no se escribio ({type(cause).__name__}) y NO se pudo devolver el punto de control apartado "
            f"({type(restore_error).__name__}): sigue guardado como {set_aside_path.name}. Devuelvalo a mano a "
            f"{checkpoint_file.name} antes de repetir, o el siguiente intento no contrastara la frescura."
        ) from cause


def _restore_checkpoint_or_log(checkpoint_file: Path, set_aside_path: Path) -> None:
    """Ante una interrupcion cruda no se la enmascara con otro fallo: la reversion fallida solo se registra."""
    try:
        restore_superseded_checkpoint(set_aside_path, checkpoint_file)
    except OSError as restore_error:
        logger.error(
            "security_journal.checkpoint_restore_failed preserved_as=%s error=%s",
            set_aside_path.name, type(restore_error).__name__,
        )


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


