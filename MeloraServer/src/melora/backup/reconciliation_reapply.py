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
* **El traspaso de propiedad es atomico** (`TransferOwnership`): si el saliente o el entrante no se resuelven (el
  entrante pudo darse de alta despues de la copia, o su digest usar una version de clave que el llavero no tiene), no se
  aplica NINGUNA mitad, se cuenta como sujeto inexistente y se avisa con un `warning`. Un entrante resucitado tambien
  omite el traspaso entero.
* Al terminar, debe haber al menos un Owner; si no, `ReapplyError` (el indice unico ya impide que haya dos).
* Los `ApplyPermissionDiff` se aplican TODOS, en orden (cada uno es una diferencia, no el conjunto), con
  `write_permission_diff`, que tambien sube `permissions_version` como la rutina del servicio. Los nombres se validan
  contra `Permission` y uno desconocido es `ReapplyError`. A una identidad resucitada no se le reaplican.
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
from melora.identity.account_state_write import write_account_status, write_permission_diff, write_role
from melora.identity.permissions import Permission
from melora.platform.keyring import Keyring
from melora.platform.security_journal.reconcile import read_journal_generation
from melora.platform.security_journal.reapply_plan import (
    ApplyPermissionDiff,
    ReapplyOperation,
    SetAccountStatus,
    SetRole,
    TransferOwnership,
    plan_security_reapply,
)

logger = logging.getLogger(__name__)

_OWNER_ROLE = "owner"
_ADMIN_ROLE = "admin"
_SELECT_USER_IDS_SQL = text("SELECT id FROM app_user")
_SELECT_KEY_VERSIONS_SQL = text("SELECT DISTINCT digest_key_version FROM app_user")
_COUNT_OWNERS_SQL = text("SELECT count(*) FROM app_user WHERE role = 'owner'")


class ReapplyError(RuntimeError):
    """La reaplicacion termino en un estado que no se puede aceptar. El mensaje no lleva identidades."""


@dataclass(frozen=True, slots=True)
class ReapplyResult:
    statuses_applied: int
    roles_applied: int
    permission_diffs_applied: int
    skipped_unknown_subject: int
    skipped_resurrected: int


async def reapply_security_state(
    connection: AsyncConnection,
    keyring: Keyring,
    journal_fields: Sequence[Mapping[str, Any]],
    resurrected_user_ids: frozenset[uuid.UUID],
) -> ReapplyResult:
    """Reaplica estado y rol de las entradas del diario con `generation` por encima del contador de la base.

    Corre en la transaccion de quien llama. `journal_fields` es la salida de `read_journal_fields`.
    """
    # La resolucion de sujetos recalcula digests con las claves del llavero, asi que un usuario cuya version de clave
    # almacenada no esta en el llavero no puede casar nunca y "no se resuelve" dejaria de significar "no esta en la
    # base". El entrante de un traspaso es el unico sujeto cuya version no viene en la linea, asi que la guarda por
    # linea no lo protege. Misma politica que la senal S5 con los tombstones (ADR-0010 §3.3.3).
    stored_versions = {row.digest_key_version for row in (await connection.execute(_SELECT_KEY_VERSIONS_SQL)).all()}
    if not stored_versions <= set(keyring.versions):
        raise ReapplyError("algun usuario de la base usa una version de clave que el llavero no tiene")
    journal_generation = await read_journal_generation(connection)
    operations = plan_security_reapply(journal_fields, journal_generation)
    user_ids = [row.id for row in (await connection.execute(_SELECT_USER_IDS_SQL)).all()]
    user_by_digest = {
        compute_subject_digest(keyring, user_id, key_version=version): user_id
        for version in keyring.versions
        for user_id in user_ids
    }

    now = datetime.now(timezone.utc)
    statuses = roles = permission_diffs = unknown = resurrected_skipped = 0
    for operation in _demotions_first_within_generation(operations):
        # Se valida antes de resolver el sujeto: un nombre desconocido es un diario que no se entiende, y eso falla
        # cerrado aunque el usuario ya no exista.
        permission_diff = _catalogued(operation) if isinstance(operation, ApplyPermissionDiff) else None
        # Antes de resolver el sujeto, y no despues: "el sujeto ya no existe" solo es una conclusion valida si la clave
        # con la que se calculo su digest estaba disponible. Sin ella no se puede distinguir un usuario borrado de uno
        # vivo, y omitir la linea dejaria a un usuario desactivado o degradado activo y con su rol antiguo, en silencio.
        if operation.subject.digest_key_version not in keyring.versions:
            raise ReapplyError(
                f"la generacion {operation.generation} del diario usa una version de clave que el llavero no tiene"
            )
        user_id = user_by_digest.get(operation.subject.subject_digest)
        if isinstance(operation, TransferOwnership):
            incoming_id = user_by_digest.get(operation.incoming.subject_digest)
            if user_id is None or incoming_id is None:
                # Atomico: media transferencia dejaria cero Owner (el saliente degradado y nadie promovido) y cada
                # arranque fallaria. Omitida entera, el saliente sigue siendo Owner y la instancia arranca; el operador
                # rehace el traspaso. Si el saliente se borro despues, la purga choca con LAST_OWNER, que es el fallo
                # ruidoso y especifico que si necesita al operador.
                unknown += 1
                logger.warning(
                    "reaplicacion de seguridad: se omitio un traspaso de propiedad entero (generacion %d) porque "
                    "uno de sus dos sujetos no se resuelve en la base restaurada",
                    operation.generation,
                )
                continue
            if incoming_id in resurrected_user_ids:
                # Se va a purgar: promoverlo no tiene sentido, y degradar solo al saliente dejaria cero Owner.
                resurrected_skipped += 1
                continue
            # Degradar antes de promover: el indice unico de Owner no admite dos filas ni un instante.
            await write_role(connection, user_id, _ADMIN_ROLE, now)
            await write_role(connection, incoming_id, _OWNER_ROLE, now)
            roles += 2
            continue
        if user_id is None:
            unknown += 1
            continue
        if permission_diff is not None:
            if user_id in resurrected_user_ids:
                resurrected_skipped += 1
                continue
            await write_permission_diff(connection, user_id, *permission_diff, now)
            permission_diffs += 1
        elif isinstance(operation, SetAccountStatus):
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
    result = ReapplyResult(statuses, roles, permission_diffs, unknown, resurrected_skipped)
    logger.info(
        "reaplicacion de seguridad: %d estado(s), %d rol(es), %d diferencia(s) de permisos, "
        "%d sujeto(s) inexistente(s) omitido(s), %d resucitada(s) omitida(s)",
        statuses,
        roles,
        permission_diffs,
        unknown,
        resurrected_skipped,
    )
    return result


def _catalogued(operation: ApplyPermissionDiff) -> tuple[frozenset[Permission], frozenset[Permission]]:
    """Los nombres del diario contra el catalogo cerrado de `Permission`; uno desconocido no se ignora."""
    try:
        return (
            frozenset(Permission(name) for name in operation.revoke),
            frozenset(Permission(name) for name in operation.restore),
        )
    except ValueError:
        raise ReapplyError(
            f"la generacion {operation.generation} del diario nombra un permiso que no esta en el catalogo"
        ) from None


def _demotions_first_within_generation(operations: list[ReapplyOperation]) -> list[ReapplyOperation]:
    """Mantiene el orden de generacion y, dentro de cada una, pone antes lo que no promueve a Owner."""

    def promotes(operation: ReapplyOperation) -> bool:
        return isinstance(operation, TransferOwnership) or (
            isinstance(operation, SetRole) and operation.role == _OWNER_ROLE
        )

    # `sorted` es estable: el orden relativo del plan se conserva dentro de cada grupo.
    return sorted(operations, key=lambda operation: (operation.generation, promotes(operation)))
