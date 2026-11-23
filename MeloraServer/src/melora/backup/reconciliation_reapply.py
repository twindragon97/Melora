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
* **Orden**: el de generacion.
* **La propiedad se resuelve por el efecto NETO de toda la cadena de traspasos**, no salto a salto (es un valor
  unico protegido por un indice que no admite dos Owner ni un instante): el Owner final es el destino del ULTIMO
  traspaso, si se resuelve y no es resucitado; si ninguno de la cadena lo es, se queda el Owner de la base. Si el
  ultimo no sirve pero un destino anterior si, **falla cerrado** (no hay retroceso: el diario dice que ese anterior
  dejo de ser Owner). Con traspasos y sin Owner en la base tambien falla cerrado (el primer salto no se puede
  validar). Se aplica una sola vez (degradar al Owner de la base y despues promover al final); los intermedios no se
  promueven nunca. La promocion se escribe en la posicion del ULTIMO traspaso del plan. Un `SetRole`, un estado
  distinto de `active` o un diff de permisos sobre el Owner protegido se omite y se cuenta SOLO si su generacion es
  posterior a la de ese traspaso (presupone un traspaso que no ocurrio). Con traspasos pero ninguno aplicable se
  protege al Owner de la base en TODAS sus entradas (ventana 0); SIN traspasos no se protege a nadie
  (`protected_owner_id` queda en `None`), y de ahi el invariante final. Activar nunca se omite. Esto evita el
  cero-Owner en cada arranque SOLO cuando hay un destino aplicable. Si no lo hay y el Owner de la copia es una identidad resucitada (el diario lo
  borro), nada puede degradarlo y la purga chocaria con `LAST_OWNER`/ME008 en cada arranque: **falla cerrado a
  proposito** con `ReapplyError`, y el operador sale con `melora break-glass`.
* **Identidades resucitadas** (las que marco el paso 4): no se les reaplica estado (reactivarlas anularia la
  contencion) ni se las promueve (se van a purgar). Las DEGRADACIONES si se aplican: si el saliente de un traspaso fue
  borrado despues, es lo que deja libre el Owner para el destino y permite que la purga no choque con `LAST_OWNER`.
* Un sujeto sin usuario existente se omite y se cuenta: pudo borrarse despues.
* Un traspaso cuyo destino no se resuelve (dado de alta despues de la copia, o con una version de clave que el
  llavero no tiene) o es resucitado se cuenta como omitido; el destino no resuelto se avisa con un `warning`.
* Al terminar se juzga el Owner que queda (`ReapplyError`; el indice unico `ux_app_user_single_owner` ya impide que
  haya dos). Las tres condiciones y cuando se exige cada una estan en el comentario del invariante final, junto al
  codigo: "debe haber un Owner" solo si se escribio un rol, y "activo" y "con sus permisos exclusivos" solo para
  quien este paso toco.
* Los `ApplyPermissionDiff` se aplican TODOS, en orden (cada uno es una diferencia, no el conjunto), con
  `write_permission_diff`, que tambien sube `permissions_version` como la rutina del servicio. Los nombres se
  validan DOS veces, y las dos cuentan: el plan (`reapply_plan`) rechaza antes lo que no sea retirable, con
  `JournalReconciliationError`, y `_catalogued` los vuelve a validar aqui contra `Permission` como defensa en
  profundidad. A una identidad resucitada no se le reaplican.
* **Operaciones que no tocan rol, estado ni permisos** (ni entran en `retains_owner` ni en `touched_user_ids`):
  `UnlinkExternalAccount` purga los datos privados del proveedor con la misma funcion que el camino vivo, y
  `MarkCredentialMustChange` pone `app_user.credential_state = 'must_change'` (D-105: solo informa). Una base
  restaurada trae hashes antiguos y el diario registra `credential_changed` sin el hash (D-88), asi que marcar es lo unico
  seguro. A una identidad resucitada no se le reaplica ninguna de las dos.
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
from melora.identity.permissions import OWNER_ONLY_PERMISSIONS, Permission
from melora.lastfm.link_store import purge_lastfm_user_data
from melora.platform.keyring import Keyring
from melora.platform.security_journal.reconcile import read_journal_generation
from melora.platform.security_journal.reapply_plan import (
    ApplyPermissionDiff,
    MarkCredentialMustChange,
    SetAccountStatus,
    TransferOwnership,
    UnlinkExternalAccount,
    plan_security_reapply,
)

logger = logging.getLogger(__name__)

_OWNER_ROLE = "owner"
_ADMIN_ROLE = "admin"
_SELECT_USER_IDS_SQL = text("SELECT id FROM app_user")
_SELECT_KEY_VERSIONS_SQL = text(
    "SELECT DISTINCT digest_key_version FROM app_user WHERE digest_key_version IS NOT NULL"
)
_COUNT_WITHOUT_DIGEST_SQL = text("SELECT count(*) FROM app_user WHERE digest_key_version IS NULL")
_SELECT_OWNER_IDS_SQL = text("SELECT id FROM app_user WHERE role = 'owner'")
_SELECT_OWNER_ID_AND_STATUS_SQL = text("SELECT id, status FROM app_user WHERE role = 'owner'")
_LASTFM_PROVIDER = "lastfm"
# El `WHERE` hace que rowcount distinga «marque a alguien» de «ya estaba marcado»: es lo que se cuenta.
_MARK_MUST_CHANGE_SQL = text(
    "UPDATE app_user SET credential_state = 'must_change' WHERE id = :user_id AND credential_state <> 'must_change'"
)
_SELECT_REVOKED_PERMISSIONS_SQL = text(
    "SELECT permission FROM user_permission_grant WHERE user_id = :user_id AND granted = false"
)


class ReapplyError(RuntimeError):
    """La reaplicacion termino en un estado que no se puede aceptar. El mensaje no lleva identidades."""


@dataclass(frozen=True, slots=True)
class ReapplyResult:
    statuses_applied: int
    roles_applied: int
    permission_diffs_applied: int
    skipped_unknown_subject: int
    skipped_resurrected: int
    #: Entradas omitidas sobre el Owner protegido (las tres ramas con `retains_owner`: rol, estado y diff de permisos).
    #: **Campo propio a proposito**: el sujeto SI existe y se
    #: omite por decision, mientras que `skipped_unknown_subject` significa exactamente «no esta en la base».
    #: Confundir los dos fue la mitad del hallazgo H1/MEDIA-1 y no se vuelve a hacer.
    skipped_protected_owner: int
    #: Con valor por defecto para no romper a quien construye el resultado sin este recuento.
    external_accounts_unlinked: int = 0
    #: Cuentas que ESTE paso paso de `ok` a `must_change` por un `credential_changed` posterior a la copia. No cuenta
    #: las que ya estaban marcadas: el recuento mide el efecto, y una segunda ejecucion da 0.
    credentials_marked_must_change: int = 0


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
    #
    # Depende de `backfill_subject_digests`, que `api_entrypoint.py` ejecuta ANTES de reconciliar: `digest_key_version`
    # es nullable (0055) y una cuenta sin relleno no tiene version. Se comprueba aparte para que "el relleno no ha
    # corrido" no se confunda con "el llavero no tiene una version".
    if (await connection.execute(_COUNT_WITHOUT_DIGEST_SQL)).scalar_one():
        raise ReapplyError("hay cuentas sin digest de sujeto: el relleno de digests no ha corrido antes de reconciliar")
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
    statuses = roles = permission_diffs = unknown = resurrected_skipped = protected_owner_skipped = 0
    exclusive_revocations = external_unlinks = credentials_marked = 0
    transfers = [operation for operation in operations if isinstance(operation, TransferOwnership)]
    last_transfer = transfers[-1] if transfers else None
    # Usuarios cuyo rol, estado o retirada de un permiso de `OWNER_ONLY_PERMISSIONS` escribio ESTE paso: el invariante
    # final solo juzga a un Owner que el paso toco. Hoy una linea del diario no puede retirar uno de esos (el plan
    # solo deja pasar lo revocable, ver `reapply_plan`); la rama se conserva como defensa en profundidad, y por si el
    # conjunto revocable crece.
    touched_user_ids: set[uuid.UUID] = set()
    final_owner_id: uuid.UUID | None = None
    protected_owner_id: uuid.UUID | None = None
    # Solo las entradas con generacion POSTERIOR a esta estan protegidas: las anteriores al traspaso que hizo Owner al
    # final describen a un usuario que todavia no lo era, y omitirlas dejaba, p. ej., un Owner desactivado (ALTA-1).
    # La propiedad se escribe en ESA misma posicion (el ultimo traspaso), de modo que ventana y promocion coinciden:
    # todo lo anterior se aplica sobre el futuro Owner como no-Owner, que es lo que el diario dice en ese momento.
    # Con traspasos pero ninguno aplicable, se protege al Owner de la base en TODAS sus entradas (ventana 0). Sin ningun
    # traspaso `protected_owner_id` queda en `None` y no se protege nada, a proposito: nada presupone un traspaso.
    protected_after_generation = 0
    # Antes de resolver la cadena: una version de clave ausente es "falta una clave", no "diario forjado" (MEDIA-2).
    # Tambien antes de resolver el sujeto: "el sujeto ya no existe" solo es una conclusion valida si la clave con la
    # que se calculo su digest estaba disponible; sin ella, omitir la linea dejaria a un usuario desactivado o
    # degradado activo y con su rol antiguo, en silencio.
    for operation in operations:
        if operation.subject.digest_key_version not in keyring.versions:
            raise ReapplyError(
                f"la generacion {operation.generation} del diario usa una version de clave que el llavero no tiene"
            )
    if transfers:
        base_owner_id = (await connection.execute(_SELECT_OWNER_IDS_SQL)).scalars().first()
        final_owner_id, transfers_unknown, transfers_resurrected = _resolve_final_owner(
            transfers, user_by_digest, resurrected_user_ids, base_owner_id, keyring
        )
        unknown += transfers_unknown
        resurrected_skipped += transfers_resurrected
        if final_owner_id is None and base_owner_id in resurrected_user_ids:
            # Sin destino aplicable nada degrada al Owner de la copia, y la purga lo borraria con ME008 en cada
            # arranque. Se falla aqui, con un mensaje que lo dice, en vez de dejar que lo haga la purga.
            raise ReapplyError(
                "el diario traspasa la propiedad a una cuenta que no existe en la copia restaurada y borra al Owner "
                "de la copia: esta restauracion no puede quedarse con un Owner valido. El operador debe recuperar "
                "el acceso con `melora break-glass` o restaurar una copia posterior a ese traspaso"
            )
        # Sin traspaso aplicable el Owner de la base se queda, y es el que no se puede degradar.
        protected_owner_id = final_owner_id or base_owner_id
        if final_owner_id is not None:
            protected_after_generation = transfers[-1].generation
    for operation in operations:
        # Se valida antes de resolver el sujeto: un nombre desconocido es un diario que no se entiende, y eso falla
        # cerrado aunque el usuario ya no exista.
        permission_diff = _catalogued(operation) if isinstance(operation, ApplyPermissionDiff) else None
        user_id = user_by_digest.get(operation.subject.subject_digest)
        if isinstance(operation, TransferOwnership):
            # La cadena entera ya se resolvio arriba: se aplica una sola vez, en el ULTIMO traspaso del plan. En el
            # primero, el ascenso previo del futuro Owner (requisito de un traspaso) se aplicaria sobre quien el codigo
            # ya hizo Owner, y degradarlo dejaba cero Owner.
            if operation is not last_transfer or final_owner_id is None:
                continue
            # Degradar antes de promover: el indice unico de Owner no admite dos filas ni un instante.
            current_owner_ids = [row.id for row in (await connection.execute(_SELECT_OWNER_IDS_SQL)).all()]
            for current_owner_id in current_owner_ids:
                if current_owner_id != final_owner_id:
                    await write_role(connection, current_owner_id, _ADMIN_ROLE, now)
                    touched_user_ids.add(current_owner_id)
                    roles += 1
            if final_owner_id not in current_owner_ids:
                await write_role(connection, final_owner_id, _OWNER_ROLE, now)
                touched_user_ids.add(final_owner_id)
                roles += 1
            continue
        if user_id is None:
            unknown += 1
            continue
        if isinstance(operation, UnlinkExternalAccount):
            # No toca rol, estado ni permisos: no puede dejar la instancia sin Owner utilizable, asi que no entra en
            # `retains_owner` ni en `touched_user_ids`. A una identidad resucitada no se le reaplica nada.
            if user_id in resurrected_user_ids:
                resurrected_skipped += 1
                continue
            await _purge_external_account_data(connection, user_id, operation.provider)
            external_unlinks += 1
            continue
        if isinstance(operation, MarkCredentialMustChange):
            # Solo informa (D-105): no restringe nada, tampoco al Owner, asi que no entra en `retains_owner` ni en
            # `touched_user_ids`. Una identidad resucitada se va a purgar: no se le reaplica nada.
            if user_id in resurrected_user_ids:
                resurrected_skipped += 1
                continue
            marked = await connection.execute(_MARK_MUST_CHANGE_SQL, {"user_id": user_id})
            credentials_marked += marked.rowcount
            continue
        # Las entradas posteriores a un traspaso presuponen que ocurrio. Si no se pudo aplicar, degradar, desactivar o
        # retirar permisos al que sigue siendo Owner lo deja sin Owner utilizable en cada arranque (un Owner
        # desactivado no se autentica y permissions.py prohibe a cualquiera actuar sobre un objetivo Owner).
        retains_owner = user_id == protected_owner_id and operation.generation > protected_after_generation
        if permission_diff is not None:
            if user_id in resurrected_user_ids:
                resurrected_skipped += 1
                continue
            if retains_owner:
                protected_owner_skipped += 1
                _warn_protected_owner_skipped("permissions_changed", operation.generation)
                continue
            await write_permission_diff(connection, user_id, *permission_diff, now)
            permission_diffs += 1
            if permission_diff[0] & OWNER_ONLY_PERMISSIONS:
                touched_user_ids.add(user_id)
                exclusive_revocations += 1
        elif isinstance(operation, SetAccountStatus):
            if user_id in resurrected_user_ids:
                resurrected_skipped += 1
                continue
            # Activar nunca se omite: solo puede mejorar la situacion, y un Owner desactivado no se autentica.
            if retains_owner and operation.status != "active":
                protected_owner_skipped += 1
                _warn_protected_owner_skipped("account_status", operation.generation)
                continue
            await write_account_status(connection, user_id, operation.status, now)
            touched_user_ids.add(user_id)
            statuses += 1
        else:
            if retains_owner:
                protected_owner_skipped += 1
                _warn_protected_owner_skipped("role", operation.generation)
                continue
            await write_role(connection, user_id, operation.role, now)
            touched_user_ids.add(user_id)
            roles += 1

    # Solo se exige si ESTE paso escribio algo que pueda dejar al Owner inservible: un rol, un estado o la retirada de
    # un permiso de `OWNER_ONLY_PERMISSIONS` (la condicion del `if` de abajo es la fuente). ...Y "ningun Owner" solo se
    # exige si ademas se escribio un rol. Sin esa guarda, el paso fallaba en cualquier base que aun no tenga Owner
    # --`_prepare` evalua la compuerta ANTES del bootstrap, y la base de pruebas esta vacia--, lo que obligaba a
    # sembrar un Owner en pruebas ajenas: un fallo falso que ademas ensuciaba estado compartido.
    #
    # El invariante final tiene tres mitades con garante distinto; la condicion del `if` y los `raise` de abajo son
    # la fuente de cuando se exige cada una:
    #   1. "como mucho un Owner": lo garantiza el indice unico parcial `ux_app_user_single_owner`, no este codigo.
    #   2. Que quede un Owner y este `active` (`permissions.py`, `can_act_on`, dice por que uno desactivado no se
    #      recupera). La de "queda uno" solo se exige si se escribio un rol (motivo arriba); la de "activo", solo
    #      a quien este paso toco.
    #   3. Que el Owner conserve `OWNER_ONLY_PERMISSIONS`, tambien solo para quien este paso toco. Desde una linea
    #      del diario hoy no se alcanza (lo impide `reapply_plan`); se queda porque cubre ademas una fila
    #      `granted = false` heredada de la copia restaurada, que no viene de ninguna linea del diario.
    #
    # Un Owner `disabled` en la propia copia no es alcanzable hoy: `permissions.py` (`can_act_on`, D-328.4) prohibe
    # desactivar al Owner y su rol solo cambia con `owner.transfer`, cuyo destino debe estar activo. Solo vendria de una
    # copia anterior a esa regla o de SQL manual. Ese estado heredado no lo causo este paso, asi que no se juzga: si
    # se juzgara, cualquier linea de estado sobre otro usuario bloquearia esa restauracion en cada arranque.
    if roles or statuses or exclusive_revocations:
        owner_rows = (await connection.execute(_SELECT_OWNER_ID_AND_STATUS_SQL)).all()
        if not owner_rows and roles:
            raise ReapplyError(
                "tras reaplicar el diario no queda ningun Owner: el operador debe recuperar el acceso con "
                "`melora break-glass`"
            )
        if any(row.status != "active" and row.id in touched_user_ids for row in owner_rows):
            raise ReapplyError(
                "tras reaplicar el diario el Owner que queda esta desactivado y no podria autenticarse ni ser "
                "reactivado por nadie: el operador debe recuperar el acceso con `melora break-glass`"
            )
        for row in owner_rows:
            if row.id in touched_user_ids and await _lacks_owner_only_permissions(connection, row.id):
                raise ReapplyError(
                    "tras reaplicar el diario el Owner que queda no conserva los permisos "
                    "exclusivos del Owner y nadie podria devolverselos: el operador debe recuperar el acceso con "
                    "`melora break-glass`"
                )
    result = ReapplyResult(
        statuses,
        roles,
        permission_diffs,
        unknown,
        resurrected_skipped,
        protected_owner_skipped,
        external_accounts_unlinked=external_unlinks,
        credentials_marked_must_change=credentials_marked,
    )
    logger.info(
        "reaplicacion de seguridad: %d estado(s), %d rol(es), %d diferencia(s) de permisos, "
        "%d vinculo(s) externo(s) eliminado(s), %d credencial(es) marcada(s) para cambiar, "
        "%d sujeto(s) inexistente(s) omitido(s), %d resucitada(s) omitida(s), "
        "%d sobre el Owner protegido omitida(s)",
        statuses,
        roles,
        permission_diffs,
        external_unlinks,
        credentials_marked,
        unknown,
        resurrected_skipped,
        protected_owner_skipped,
    )
    return result


async def _purge_external_account_data(connection: AsyncConnection, user_id: uuid.UUID, provider: str) -> None:
    """Deja el estado final de `LastFmLinkStore.unlink`: credencial, token pendiente y datos privados de scrobbling.

    El plan ya limito `provider` a `_KNOWN_EXTERNAL_PROVIDERS`. La secuencia NO se repite aqui: es la de
    `purge_lastfm_user_data`, la misma funcion que llama el camino vivo, asi que el orden esta escrito una sola vez.

    Diferencias con el vivo, todas legitimas y todas aqui por omision: no toma el vinculo con `FOR UPDATE` (corre al
    arrancar, sin concurrencia), no audita (la reconciliacion se audita una vez, en el paso 8) y no hace `stage` en el
    diario (reaplica una linea que ya existe). Y purga los datos SIEMPRE (`purge_user_data=True`), aunque la copia no
    traiga fila de vinculo, porque lo que cuenta es el estado final.
    """
    if provider != _LASTFM_PROVIDER:
        raise ReapplyError("el diario nombra un proveedor externo sin eliminacion definida")
    await purge_lastfm_user_data(connection, user_id, purge_user_data=True)


async def _lacks_owner_only_permissions(connection: AsyncConnection, owner_id: uuid.UUID) -> bool:
    """Si al Owner le queda retirado algo de `OWNER_ONLY_PERMISSIONS`.

    `resolve_permissions` (identity/permissions.py) descuenta toda revocacion individual del paquete del rol, tambien
    al Owner; por eso la fila `granted = false` es la que decide, no el rol.
    """
    revoked = {row.permission for row in (await connection.execute(
        _SELECT_REVOKED_PERMISSIONS_SQL, {"user_id": owner_id}
    )).all()}
    return bool(revoked & {permission.value for permission in OWNER_ONLY_PERMISSIONS})


def _warn_protected_owner_skipped(entry_kind: str, generation: int) -> None:
    """Deja rastro de una retencion de propiedad contraria al diario.

    El recuento ya tiene clave propia en la entrada de auditoria; el `warning` deja ademas la generacion y el tipo.
    Solo se llama cuando se retuvo algo de verdad: lo que decide la ventana de `reapply_security_state`
    (`protected_after_generation`), que con ventana 0 tambien alcanza a entradas anteriores a un traspaso no aplicable.
    """
    logger.warning(
        "reaplicacion de seguridad: se omitio una entrada de %s (generacion %d) porque afecta al Owner protegido",
        entry_kind,
        generation,
    )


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


def _digests_of_incoming(
    incoming_digest: bytes, user_by_digest: Mapping[bytes, uuid.UUID], keyring: Keyring
) -> set[bytes]:
    """Los digests con los que el diario puede nombrar despues a ese destino.

    `to_digest` no lleva la version de clave y la linea siguiente puede usar otra, asi que si el destino existe se
    admiten todas las versiones del llavero. Si no existe en la base, solo se conoce el digest de la propia linea.
    """
    incoming_id = user_by_digest.get(incoming_digest)
    if incoming_id is None:
        return {incoming_digest}
    return {compute_subject_digest(keyring, incoming_id, key_version=version) for version in keyring.versions}


def _resolve_final_owner(
    transfers: list[TransferOwnership],
    user_by_digest: Mapping[bytes, uuid.UUID],
    resurrected_user_ids: frozenset[uuid.UUID],
    base_owner_id: uuid.UUID | None,
    keyring: Keyring,
) -> tuple[uuid.UUID | None, int, int]:
    """Efecto NETO de la cadena de traspasos: (Owner final o None, omitidos por inexistentes, por resucitados).

    La propiedad es un valor unico, no una suma de deltas: reproducir los saltos uno a uno deja dos Owner (A->B->C con B
    borrado despues) o ninguno. Basta el extremo: el destino del ULTIMO traspaso, si se resuelve y no es una identidad
    resucitada (se va a purgar). Los intermedios no se promueven nunca, tampoco como retroceso: si el ultimo destino
    no sirve pero uno anterior si, falla cerrado (el diario dice que ese anterior dejo de ser Owner). `None` = ningun
    destino aplicable: el Owner de la base se queda.

    La cadena se valida ANTES, en espacio de digests: el saliente de cada traspaso tiene que ser el Owner nominal en
    ese punto (el de la base para el primero; el `to_digest` del anterior para los demas). Asi un intermedio que no
    existe en la base no rompe la cadena, y una linea forjada con un `to_digest` suelto no nombra un Owner. Sin Owner
    en la base no hay digest inicial: con traspasos falla cerrado en vez de aceptar el primer salto a ciegas.
    """
    if base_owner_id is None:
        # Sin Owner no hay digest inicial y el primer salto se aceptaria a ciegas: una sola linea con un `to_digest`
        # arbitrario promoveria a quien nombre. Aplica igual a una copia sin fila de Owner (volcado recortado).
        raise ReapplyError(
            "el diario traspasa la propiedad pero la base restaurada no tiene Owner: no se puede validar el primer "
            "traspaso. El operador debe recuperar el acceso con `melora break-glass`"
        )
    nominal_digests = {
        compute_subject_digest(keyring, base_owner_id, key_version=version) for version in keyring.versions
    }
    for transfer in transfers:
        if transfer.subject.subject_digest not in nominal_digests:
            raise ReapplyError(
                f"la generacion {transfer.generation} del diario traspasa la propiedad desde quien no era el Owner"
            )
        nominal_digests = _digests_of_incoming(transfer.incoming.subject_digest, user_by_digest, keyring)
    last_transfer = transfers[-1]
    last_owner_id: uuid.UUID | None = None
    earlier_destination_usable = False
    unknown = resurrected = 0
    for transfer in transfers:
        incoming_id = user_by_digest.get(transfer.incoming.subject_digest)
        if incoming_id is None:
            # El destino pudo darse de alta despues de la copia, o su digest usar una version de clave ausente.
            unknown += 1
            logger.warning(
                "reaplicacion de seguridad: se omitio un traspaso de propiedad (generacion %d) porque su destino "
                "no se resuelve en la base restaurada",
                transfer.generation,
            )
        elif incoming_id in resurrected_user_ids:
            resurrected += 1
        elif transfer is last_transfer:
            last_owner_id = incoming_id
        else:
            earlier_destination_usable = True
    if last_owner_id is None and earlier_destination_usable:
        # El diario dice que ese intermedio dejo de ser Owner (y puede que lo desactivara o le quitara permisos):
        # retroceder a el recuperaria la propiedad para un ex-Owner, contra el diario. Entre "la instancia no
        # arranca y el operador usa el cristal roto" y "un ex-Owner la recupera en silencio" se elige la primera,
        # igual que en ALTA-1.
        raise ReapplyError(
            "el ultimo traspaso de propiedad del diario apunta a una cuenta que no existe en la copia restaurada o "
            "que el diario borro, y los destinos anteriores ya dejaron de ser Owner: esta restauracion no puede "
            "quedarse con un Owner que el diario respalde. El operador debe recuperar el acceso con "
            "`melora break-glass` o restaurar una copia posterior a esos traspasos"
        )
    return last_owner_id, unknown, resurrected
