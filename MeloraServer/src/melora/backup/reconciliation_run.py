"""El orquestador de la reconciliacion de restauracion: pasos 0 a 8 en orden (ADR-0004 §8.4, M25 P4).

Cada paso vive en su modulo; aqui solo esta el orden, la ficha de exclusion, el latido y el fallo marcado.

Reglas que este modulo sostiene:

* **El orden no es una preferencia.** Las funciones privilegiadas de los pasos 3, 5 y 6 exigen
  `restore_reconciliation.state = 'running'`, asi que primero se reclama.
* **Un fallo se marca y se relanza.** `mark_failed` recibe el numero de paso y un codigo FIJO por paso: jamas
  el mensaje de una excepcion, que puede llevar un correo o una ruta. La compuerta nunca se abre por tiempo
  agotado ni por reintentos: el arranque termina con codigo distinto de cero.
* **El latido siempre termina.** Es una tarea propia de este modulo y `_heartbeat_running` la cierra en el
  camino bueno, en el de error y si cancelan.
* Ningun `user_id`, digest ni seudonimo en logs ni en mensajes: solo recuentos.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy.ext.asyncio import AsyncEngine

from melora.backup.reconciliation_audit_retention import apply_audit_retention
from melora.backup.reconciliation_claim import (
    DEFAULT_HEARTBEAT_PERIOD_SECONDS,
    DEFAULT_LEASE_SECONDS,
    ReconciliationClaimLost,
    assert_claim_held,
    claim_reconciliation,
    heartbeat,
    mark_failed,
    new_claimant_id,
)
from melora.backup.reconciliation_close import ReconciliationCounts, close_reconciliation
from melora.backup.reconciliation_reapply import ReapplyError, reapply_security_state
from melora.backup.reconciliation_purge import purge_resurrected_identities
from melora.backup.reconciliation_verify import verify_no_residue
from melora.lastfm.purge_pending_marker import PURGE_COMMAND, write_purge_pending_marker
from melora.platform.keyring import Keyring
from melora.platform.security_journal.reconcile import (
    JournalReconciliationError,
    append_missing_tombstones,
    contain_resurrected_identities,
    read_effective_records,
    read_journal_fields,
    replay_journal_into_mirror,
    restore_tombstones,
)
from melora.platform.security_journal.writer import journal_path

logger = logging.getLogger(__name__)

#: El paso «4b» (reaplicar estado y rol): `failed_step` es entero y la secuencia 0-8 esta congelada (cuerpo SQL de la
#: 0079, reutilizado por la 0081 y la 0083), asi que se registra como paso 4 con un codigo propio. No se renumera.
REAPPLY_STEP_LABEL = "4b"

#: Un codigo fijo por paso; cumplen `ERROR_CODE_PATTERN` (lo comprueba una prueba).
CLAIM_STEP = 0

STEP_ERROR_CODES: dict[int | str, str] = {
    CLAIM_STEP: "claim_failed",
    1: "journal_read_failed",
    2: "journal_append_failed",
    3: "tombstone_restore_failed",
    4: "containment_failed",
    REAPPLY_STEP_LABEL: "security_reapply_failed",
    5: "purge_failed",
    6: "audit_retention_failed",
    7: "verification_failed",
    8: "close_failed",
}


class ReconciliationStepError(RuntimeError):
    """Un paso fallo con una excepcion no saneada. Lleva SOLO paso, clase original y SQLSTATE."""


#: Pasan tal cual por ser del subsistema y estar escritas sin datos personales. `ReconciliationClaimLost` no
#: esta aqui porque se trata aparte (no marca `failed`).
_SANITIZED_ERRORS = (JournalReconciliationError, ReapplyError, ReconciliationStepError)


def _sanitize_step_error(error: Exception, code_key: int | str) -> ReconciliationStepError:
    sqlstate = getattr(getattr(error, "orig", None), "sqlstate", None)
    detail = f"{type(error).__name__}, sqlstate={sqlstate}" if sqlstate else type(error).__name__
    return ReconciliationStepError(f"la reconciliacion fallo en el paso {code_key} ({detail})")


@dataclass(frozen=True, slots=True)
class ReconciliationOutcome:
    """`completed` si esta replica la ejecuto entera; si no, `held_by` dice quien la tiene (lease vivo)."""

    completed: bool
    held_by: str | None = None
    #: No hacia falta: la compuerta ya estaba abierta al reclamar. El llamador sigue, no espera.
    not_needed: bool = False


@dataclass(slots=True)
class _Progress:
    """El paso en curso: es lo que `mark_failed` necesita saber cuando algo lanza."""

    step: int = 1
    #: Clave de `STEP_ERROR_CODES`; difiere de `step` solo en el paso 4b, que se registra como 4.
    code_key: int | str = 1


async def run_reconciliation(
    engine: AsyncEngine,
    keyring: Keyring,
    *,
    instance_directory: Path,
    claimant: str | None = None,
    lease_seconds: float = DEFAULT_LEASE_SECONDS,
    heartbeat_period_seconds: float = DEFAULT_HEARTBEAT_PERIOD_SECONDS,
) -> ReconciliationOutcome:
    """Reclama y ejecuta los pasos 1 a 8. `engine` conecta como `melora_owner` (ADR-0004 §8.4, enmienda M25 P4).

    Si otra replica tiene la reclamacion con el lease vivo, NO es un error: devuelve
    `ReconciliationOutcome(completed=False, held_by=...)` sin tocar nada y el llamador decide como esperar.
    Si un paso falla, marca `failed` con su numero y relanza la excepcion original. Si la reclamacion se
    pierde, no se marca nada (ya no es nuestra) y `ReconciliationClaimLost` sale.
    """
    claimant = claimant or new_claimant_id()
    try:
        claim = await claim_reconciliation(
            engine,
            claimant=claimant,
            instance_directory=instance_directory,
            keyring=keyring,
            lease_seconds=lease_seconds,
        )
    except (ReconciliationClaimLost, *_SANITIZED_ERRORS):
        raise
    except Exception as error:
        # Paso 0: no hay reclamacion que marcar `failed` (acaba de fallar) y marcarla escribiria sin ser el
        # reclamante. La reclamacion evalua la compuerta dentro de su transaccion, asi que toca llavero y diario:
        # mismo saneado y mismo `from None` que los pasos.
        raise _sanitize_step_error(error, CLAIM_STEP) from None
    if not claim.claimed:
        return ReconciliationOutcome(
            completed=False, held_by=claim.held_by, not_needed=claim.not_needed
        )

    progress = _Progress()
    async with _heartbeat_running(
        engine, claimant, lease_seconds=lease_seconds, period_seconds=heartbeat_period_seconds
    ) as claim_lost:
        try:
            counts = await _run_steps(
                engine, keyring, claimant, instance_directory, claim_lost, progress
            )
        except ReconciliationClaimLost:
            # La reclamacion ya no es nuestra: no se marca `failed` (marcaria la de otra replica).
            raise
        except _SANITIZED_ERRORS:
            # Tipos propios del subsistema, cuyos mensajes ya se escriben sin user_id, digest ni seudonimo.
            await _mark_failed_or_log(engine, claimant, progress.step, progress.code_key)
            raise
        except Exception as error:
            await _mark_failed_or_log(engine, claimant, progress.step, progress.code_key)
            # `from None` NO es opcional: sin el, la excepcion original viaja en `__cause__`/`__context__` y el
            # arranque la vuelca en el traceback, con el `DETAIL` de PostgreSQL (la fila entera o un seudonimo)
            # que `hide_parameters=True` no oculta. Es lo unico que impide que vuelva a aparecer.
            raise _sanitize_step_error(error, progress.code_key) from None
    logger.info(
        "reconciliacion completada: %d generacion(es) reproducida(s), %d tombstone(s) restaurado(s), "
        "%d usuario(s) desactivado(s)",
        counts.generations_replayed,
        counts.tombstones_restored,
        counts.users_disabled,
    )
    return ReconciliationOutcome(completed=True)


async def _run_steps(
    engine: AsyncEngine,
    keyring: Keyring,
    claimant: str,
    instance_directory: Path,
    claim_lost: asyncio.Event,
    progress: _Progress,
) -> ReconciliationCounts:
    journal_file = journal_path(instance_directory)

    def enter(step: int, code_key: int | str | None = None) -> None:
        progress.step = step
        progress.code_key = step if code_key is None else code_key
        if claim_lost.is_set():
            raise ReconciliationClaimLost("el latido perdio la reclamacion de la reconciliacion")

    enter(1)
    records = await asyncio.to_thread(read_effective_records, journal_file, keyring)

    enter(2)
    await append_missing_tombstones(engine, journal_file)

    enter(3)
    async with engine.begin() as connection:
        await assert_claim_held(connection, claimant=claimant)
        restored = await restore_tombstones(connection, records)

    enter(4)
    async with engine.begin() as connection:
        await assert_claim_held(connection, claimant=claimant)
        containment = await contain_resurrected_identities(connection, keyring, records)

    enter(4, REAPPLY_STEP_LABEL)
    # Se lee despues del paso 2 (el vaciado puede haber anexado lineas) y lo usan 4b y 8: nada anexa entre medias.
    journal_fields = await asyncio.to_thread(read_journal_fields, journal_file)
    async with engine.begin() as connection:
        await assert_claim_held(connection, claimant=claimant)
        reapplied = await reapply_security_state(
            connection, keyring, journal_fields, frozenset(containment.pseudonyms_by_user_id)
        )
    if reapplied.external_accounts_unlinked:
        # Hubo un purgado posterior a la copia: las cachés compartidas de Last.fm (sin linea de diario) han vuelto.
        # Tras confirmar la reaplicacion, no dentro de su transaccion; se repite en una reanudacion y es idempotente.
        #
        # El marcador es un AVISO y la reconciliacion es el camino critico, asi que un fallo al escribirlo NO la
        # tumba: se registra y se sigue. Misma politica que el vaciado del diario tras una operacion ya confirmada
        # (`_flush_journal_after_commit` en `identity/user_deletion.py`). Sin esto, un volumen de instancia de solo
        # lectura o un disco lleno harian fallar el paso 4b DESPUES de haber reaplicado, que es lo peor de los dos
        # mundos: el estado ya cambio y la reconciliacion no cierra.
        try:
            write_purge_pending_marker(instance_directory, unlink_lines=reapplied.external_accounts_unlinked)
        except OSError as error:
            logger.error(
                "reconciliacion: no se pudo dejar el marcador de purgado pendiente (%s); ejecuta `%s` igualmente",
                type(error).__name__,
                PURGE_COMMAND,
            )
        logger.warning(
            "reconciliacion: las cachés compartidas de Last.fm han vuelto con la copia; ejecuta `%s`", PURGE_COMMAND
        )

    enter(5)
    await _assert_held(engine, claimant)
    await purge_resurrected_identities(engine, containment.pseudonyms_by_user_id)

    enter(6)
    await _assert_held(engine, claimant)
    await apply_audit_retention(engine)

    enter(7)
    async with engine.connect() as connection:
        await verify_no_residue(connection, keyring, records)
        await connection.rollback()

    enter(8)
    # El paso 8 escribe el espejo, asi que tambien comprueba la ficha. Como el 5 y el 6, antes: la funcion abre sus
    # propias conexiones y transacciones, y no admite una conexion ajena donde comprobar.
    await _assert_held(engine, claimant)
    replay = await replay_journal_into_mirror(engine, journal_fields)
    counts = ReconciliationCounts(
        generations_replayed=replay.replayed,
        tombstones_restored=restored.inserted,
        users_disabled=containment.users_disabled,
        statuses_reapplied=reapplied.statuses_applied,
        roles_reapplied=reapplied.roles_applied,
        permission_diffs_reapplied=reapplied.permission_diffs_applied,
        reapply_skipped=reapplied.skipped_unknown_subject + reapplied.skipped_resurrected,
        reapply_protected_owner_skipped=reapplied.skipped_protected_owner,
        external_accounts_unlinked=reapplied.external_accounts_unlinked,
        credentials_marked_must_change=reapplied.credentials_marked_must_change,
    )
    await close_reconciliation(
        engine, claimant=claimant, instance_directory=instance_directory, counts=counts
    )
    return counts


async def _assert_held(engine: AsyncEngine, claimant: str) -> None:
    """La ficha de exclusion para los pasos cuyas transacciones abre otro modulo."""
    async with engine.begin() as connection:
        await assert_claim_held(connection, claimant=claimant)


async def _mark_failed_or_log(engine: AsyncEngine, claimant: str, step: int, code_key: int | str) -> None:
    try:
        await mark_failed(engine, claimant=claimant, step=step, error_code=STEP_ERROR_CODES[code_key])
    except Exception as marking_error:  # noqa: BLE001 - el fallo original es el que importa y se relanza
        logger.error(
            "no se pudo marcar el fallo de la reconciliacion en el paso %d (%s)", step, type(marking_error).__name__
        )


@asynccontextmanager
async def _heartbeat_running(
    engine: AsyncEngine, claimant: str, *, lease_seconds: float, period_seconds: float
) -> AsyncIterator[asyncio.Event]:
    """Renueva el lease mientras dura el bloque y GARANTIZA que la tarea ha terminado al salir.

    Entrega un evento que se activa si el latido descubre que la reclamacion ya no es nuestra. Se sale con
    `finally`: camino bueno, excepcion y cancelacion pasan por el mismo cierre, que relanza lo que llegue intacto.
    """
    claim_lost = asyncio.Event()
    task = asyncio.ensure_future(_heartbeat_loop(engine, claimant, lease_seconds, period_seconds, claim_lost))
    try:
        yield claim_lost
    finally:
        await _stop_task(task)


async def _heartbeat_loop(
    engine: AsyncEngine, claimant: str, lease_seconds: float, period_seconds: float, claim_lost: asyncio.Event
) -> None:
    while True:
        await asyncio.sleep(period_seconds)
        try:
            await heartbeat(engine, claimant=claimant, lease_seconds=lease_seconds)
        except ReconciliationClaimLost:
            claim_lost.set()
            return
        except Exception as error:  # noqa: BLE001 - un latido perdido se tolera: el lease aguanta dos
            logger.warning("latido de la reconciliacion fallido (%s); se reintenta", type(error).__name__)


async def _stop_task(task: asyncio.Future[None]) -> None:
    """Cancela y ESPERA a la tarea; si cancelan al que espera, termina de esperar y relanza la cancelacion."""
    task.cancel()
    waiter_cancelled = False
    while not task.done():
        try:
            await asyncio.wait({task})
        except asyncio.CancelledError:
            waiter_cancelled = True
    if not task.cancelled():
        task.exception()  # marcada como recuperada: ya se registro lo que hacia falta
    if waiter_cancelled:
        raise asyncio.CancelledError
