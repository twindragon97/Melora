"""Paso 5, fase B de la reconciliacion: purga de las identidades resucitadas (ADR-0004 §8.4-§8.5, M25 P4-7).

Vive en `backup/` y no en `platform/security_journal/` porque no nombra el diario: trabaja solo contra la base, y
desde aqui puede llamar a la rutina REAL del borrado normal (`identity/user_deletion`) en vez de copiarla (§8.5:
la misma rutina, porque dos que deban hacer lo mismo divergen).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine

from melora.identity.user_deletion import delete_private_state, mark_scheduler_pause_author_deleted
from melora.platform.security_journal.reconcile import JournalReconciliationError

_USER_EXISTS_SQL = text("SELECT 1 FROM app_user WHERE id = :user_id")
# El seudonimo es el del tombstone que el paso 3 restauro del diario, enlazado por el digest que la propia fila de
# `app_user` lleva (el mismo que lee la funcion). Nunca se genera uno nuevo.
_TOMBSTONE_PSEUDONYM_SQL = text(
    "SELECT t.pseudonym FROM app_user AS u JOIN user_tombstone AS t ON t.subject_digest = u.subject_digest "
    "WHERE u.id = :user_id"
)
# Modo reconciliacion de la misma rutina que el borrado normal (0079): no sube el contador ni escribe en el espejo.
_PURGE_USER_SQL = text(
    "SELECT result_actor_rows, result_target_rows FROM public.delete_user_account(:user_id, :pseudonym, true)"
)


@dataclass(frozen=True, slots=True)
class PurgeResult:
    """Lo que dejo la fase B. Solo recuentos."""

    identities_purged: int
    already_absent: int
    audit_rows_as_actor: int
    audit_rows_as_target: int


async def purge_resurrected_identities(engine: AsyncEngine, user_ids: frozenset[uuid.UUID]) -> PurgeResult:
    """Purga cada identidad resucitada, UNA transaccion por identidad.

    Como el borrado normal, y en su orden: marca la pausa de cola de la cuenta y avisa al planificador, borra el
    estado privado y llama a `public.delete_user_account` en modo reconciliacion (0079), que seudonimiza la
    auditoria ANTES de borrar la fila (ADR-0006 §13.3). No escribe una entrada de auditoria por identidad: la
    reconciliacion se audita una vez, en el paso 8.

    Idempotente: una identidad que ya no esta cuenta como `already_absent`. Si una falla, falla la reconciliacion
    (las ya purgadas quedan purgadas: cada transaccion es independiente y repetir es seguro). `engine` debe ser el
    de `melora_owner` con la reconciliacion reclamada. Los fallos solo llevan la clase y el SQLSTATE: ni `user_id`
    ni digest ni seudonimo.
    """
    purged = absent = actor_rows = target_rows = 0
    for user_id in sorted(user_ids):
        try:
            async with engine.begin() as connection:
                if (await connection.execute(_USER_EXISTS_SQL, {"user_id": user_id})).first() is None:
                    absent += 1
                    continue
                pseudonym = (await connection.execute(_TOMBSTONE_PSEUDONYM_SQL, {"user_id": user_id})).scalar()
                if pseudonym is None:
                    raise JournalReconciliationError("una identidad resucitada no tiene tombstone restaurado")
                await mark_scheduler_pause_author_deleted(connection, user_id)
                await delete_private_state(connection, user_id)
                row = (await connection.execute(_PURGE_USER_SQL, {"user_id": user_id, "pseudonym": pseudonym})).one()
        except SQLAlchemyError as error:
            sqlstate = getattr(getattr(error, "orig", None), "sqlstate", None)
            raise JournalReconciliationError(
                f"la purga de una identidad fallo ({type(error).__name__}, sqlstate={sqlstate})"
            ) from None
        purged += 1
        actor_rows += row.result_actor_rows
        target_rows += row.result_target_rows
    return PurgeResult(
        identities_purged=purged,
        already_absent=absent,
        audit_rows_as_actor=actor_rows,
        audit_rows_as_target=target_rows,
    )
