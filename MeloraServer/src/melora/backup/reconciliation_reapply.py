"""Paso 4b de la reconciliacion: reaplicar ESTADO y ROL del diario sobre la base restaurada (M25 P4 ronda 2, B2-b).

Va entre la contencion (4) y la purga (5), y tiene que ir ANTES de la purga: si el Owner A traspaso a B y despues se
borro a A, la base restaurada tiene a A como unico Owner y la purga de A fallaria con `LAST_OWNER` en cada arranque.

Reglas de este modulo:

* **Misma rutina que los servicios** (ADR-0004 §8.5): la escritura es `identity.account_state_write`, que tambien
  usan `UserStatusService`, `UserAccessService` y `OwnerTransferService`. Aqui NO se escribe en el diario (el paso 8
  falla cerrado si el espejo se mueve), NO se audita por identidad (la reconciliacion se audita una vez, en el
  paso 8) y NO se avisa a nadie (el paso 4 ya revoco todas las sesiones).
* **El sujeto se resuelve como la contencion**: calculando el digest de cada `user_id` con las claves del llavero y
  comparando; nunca leyendo `app_user.subject_digest`, que el relleno deja con la version de clave de aquel dia.
  El diario no registra la version de clave del destino de un traspaso (`to_digest`), y cambiar el formato de
  escritura invalidaria los diarios ya escritos; por eso se prueban TODAS las versiones del llavero. Para un sujeto
  con version conocida el efecto es el mismo: un digest HMAC de 32 bytes no colisiona entre claves distintas.
* **Orden**: el de generacion; dentro de una generacion, las degradaciones antes que las promociones (el indice
  unico de Owner no admite dos filas ni un instante; el planificador ya emite la pareja de un traspaso asi). No se
  agrupan degradaciones y promociones de TODO el diario: un usuario promovido en la generacion 5 y degradado en la 7
  quedaria mal.
* **Identidades resucitadas** (las que marco el paso 4): no se les reaplica estado (reactivarlas anularia la
  contencion) ni se las promueve (se van a purgar). Las DEGRADACIONES si se aplican: si el saliente de un traspaso fue
  borrado despues, es lo que deja libre el Owner para el destino y permite que la purga no choque con `LAST_OWNER`.
* Un sujeto sin usuario existente se omite y se cuenta: pudo borrarse despues.
* Al terminar, debe haber al menos un Owner; si no, `ReapplyError` (el indice unico ya impide que haya dos).
* Los `ApplyPermissionDiff` del plan los reaplica B2-c: aqui se cuentan y se dejan pasar.
* Ningun `user_id`, digest ni seudonimo en mensajes: solo recuentos.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from melora.audit.tombstone import compute_subject_digest
from melora.identity.account_state_write import write_account_status, write_role
from melora.platform.keyring import Keyring
from melora.platform.security_journal.reconcile import read_journal_generation
from melora.platform.security_journal.reapply_plan import (
    ApplyPermissionDiff,
    ReapplyOperation,
    SetAccountStatus,
    SetRole,
    plan_security_reapply,
)

logger = logging.getLogger(__name__)

_OWNER_ROLE = "owner"
_SELECT_USER_IDS_SQL = text("SELECT id FROM app_user")
_COUNT_OWNERS_SQL = text("SELECT count(*) FROM app_user WHERE role = 'owner'")


class ReapplyError(RuntimeError):
    """La reaplicacion termino en un estado que no se puede aceptar. El mensaje no lleva identidades."""


@dataclass(frozen=True, slots=True)
class ReapplyResult:
    statuses_applied: int
    roles_applied: int
    skipped_unknown_subject: int
    skipped_resurrected: int
    permission_diffs_deferred: int


async def reapply_security_state(
    connection: AsyncConnection,
    keyring: Keyring,
    journal_fields: Sequence[Mapping[str, Any]],
    resurrected_user_ids: frozenset[uuid.UUID],
) -> ReapplyResult:
    """Reaplica estado y rol de las entradas del diario con `generation` por encima del contador de la base.

    Corre en la transaccion de quien llama. `journal_fields` es la salida de `read_journal_fields`.
    """
    journal_generation = await read_journal_generation(connection)
    operations = plan_security_reapply(journal_fields, journal_generation)
    user_ids = [row.id for row in (await connection.execute(_SELECT_USER_IDS_SQL)).all()]
    user_by_digest = {
        compute_subject_digest(keyring, user_id, key_version=version): user_id
        for version in keyring.versions
        for user_id in user_ids
    }

    now = datetime.now(timezone.utc)
    statuses = roles = unknown = resurrected_skipped = deferred = 0
    for operation in _demotions_first_within_generation(operations):
        if isinstance(operation, ApplyPermissionDiff):
            deferred += 1
            continue
        user_id = user_by_digest.get(operation.subject.subject_digest)
        if user_id is None:
            unknown += 1
            continue
        if isinstance(operation, SetAccountStatus):
            if user_id in resurrected_user_ids:
                resurrected_skipped += 1
                continue
            await write_account_status(connection, user_id, operation.status, now)
            statuses += 1
        else:
            if user_id in resurrected_user_ids and operation.role == _OWNER_ROLE:
                resurrected_skipped += 1
                continue
            await write_role(connection, user_id, operation.role, now)
            roles += 1

    # Solo se exige si ESTE paso toco el rol de alguien. La comprobacion existe para detectar que la
    # reaplicacion dejo la instancia sin Owner, y si no se escribio ningun rol no puede haberlo causado. Sin este
    # `roles` delante, el paso fallaba en cualquier base que aun no tenga Owner --`_prepare` evalua la compuerta
    # ANTES del bootstrap, y la base de pruebas esta vacia--, lo que obligaba a sembrar un Owner en pruebas
    # ajenas: un fallo falso que ademas ensuciaba estado compartido.
    if roles and (await connection.execute(_COUNT_OWNERS_SQL)).scalar_one() < 1:
        raise ReapplyError("tras reaplicar el diario no queda ningun Owner")
    result = ReapplyResult(statuses, roles, unknown, resurrected_skipped, deferred)
    logger.info(
        "reaplicacion de seguridad: %d estado(s), %d rol(es), %d sujeto(s) inexistente(s) omitido(s), "
        "%d resucitada(s) omitida(s), %d diferencia(s) de permisos pendiente(s)",
        statuses,
        roles,
        unknown,
        resurrected_skipped,
        deferred,
    )
    return result


def _demotions_first_within_generation(operations: list[ReapplyOperation]) -> list[ReapplyOperation]:
    """Mantiene el orden de generacion y, dentro de cada una, pone antes lo que no promueve a Owner."""

    def promotes(operation: ReapplyOperation) -> bool:
        return isinstance(operation, SetRole) and operation.role == _OWNER_ROLE

    # `sorted` es estable: el orden relativo del plan se conserva dentro de cada grupo.
    return sorted(operations, key=lambda operation: (operation.generation, promotes(operation)))
