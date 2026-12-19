"""Eliminación de un usuario desde la consola del servidor.

Es el camino de consola, igual que `create_user` lo es del alta; el borrado
desde la API (`user_account_deletion`) comparte el núcleo de este módulo. Es
necesario porque la migración 0007 puso `ON DELETE RESTRICT` en las claves
foráneas de `audit_event`: eliminar a un usuario con rastro **falla** salvo que
se haga en el único orden seguro, que es lo que implementa este módulo.

## El orden, y por qué no admite otro

Todo en **una** transacción, en este orden:

1. escribir la entrada `users.delete` con el usuario como objetivo (la función
   SQL la exige);
2. borrar el estado privado del usuario (`USER_SCOPED_TABLES`);
3. `public.delete_user_account` (migración 0064), que bloquea al usuario,
   rechaza al último Owner, crea el tombstone, seudonimiza la auditoría, borra
   la fila de usuario y escribe la fila espejo `user_deleted` del diario;
4. commit, y solo después anexar esa fila al fichero del diario.

Las claves foráneas `RESTRICT` de `audit_event` siguen avisando si alguien
borra la fila de usuario por otro camino. Si la transacción falla en cualquier
punto, no queda nada a medias: ni usuario borrado sin rastro ni rastro
seudonimizado de un usuario que sigue existiendo.

## Auditoría estricta

Usa `record`, no `best_effort_audit`. Es una eliminación administrativa, justo
lo que `audit/store.py` dice que no debe heredar la tolerancia por defecto: si
el rastro no se puede escribir, el usuario no se borra.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, create_async_engine
from sqlalchemy.pool import NullPool

from melora.audit.entry import (
    AuditAction,
    AuditActor,
    AuditEntry,
    AuditOutcome,
    AuditTargetUser,
    ChangeSummary,
)
from melora.audit.store import record
from melora.audit.tombstone import generate_pseudonym
from melora.data.user_scoped_tables import USER_SCOPED_TABLES
from melora.data.advisory_lock import (
    acquire_personalization_instance_gate,
    acquire_personalization_user_lock,
)
from melora.identity.account_events_notify import notify_sessions_revoked
from melora.identity.permissions import Role
from melora.platform.config import Settings, security_journal_directory
from melora.platform.errors import PersonalizationLockTimeoutError
from melora.platform.keyring import Keyring
from melora.platform.security_journal.writer import flush, journal_path

logger = logging.getLogger(__name__)


class UserDeletionError(Exception):
    """Una eliminación que no se puede hacer, con un motivo para una persona.

    Nunca lleva un identificador de usuario en el mensaje: acaba en el
    terminal y en los registros.
    """


class LastOwnerDeletionError(UserDeletionError):
    """La función SQL rechazó la cuenta por ser el último Owner (ME008)."""


@dataclass(frozen=True, slots=True)
class DeletedUser:
    """El resultado de una eliminación. Solo el seudónimo, que es seguro de mostrar."""

    pseudonym: str
    audit_rows_as_actor: int
    audit_rows_as_target: int


_SELECT_USER_ID_SQL = text("SELECT id FROM app_user WHERE lower(username) = lower(:username)")

# `FOR UPDATE`: el usuario queda bloqueado hasta el final de la transacción, de
# modo que ni un cambio de rol ni de estado concurrente invalidan la
# comprobación del último Owner entre que se hace y se borra.
_SELECT_USER_SQL = text(
    "SELECT id, display_name, role, status FROM app_user "
    "WHERE lower(username) = lower(:username) FOR UPDATE"
)

# Cuenta Owners **activos o no**: la invariante es "como maximo un Owner", no
# "como maximo un Owner activo", y asi la escribe `ux_app_user_single_owner`
# (migracion `0003`); `bootstrap.py` cuenta igual (ver `_owner_id`, que no
# filtra por `status`). Si filtrase por `status = 'active'`, un Owner
# `disabled` no seria el ultimo Owner de nadie y se podria borrar dejando la
# instancia con cero.
_COUNT_OTHER_OWNERS_SQL = text(
    "SELECT count(*) FROM app_user WHERE role = 'owner' AND id <> :user_id"
)

# La autoridad es la función SQL (migración 0064); la comprobación previa de
# arriba solo adelanta el mensaje.
_DELETE_USER_ACCOUNT_SQL = text(
    "SELECT result_pseudonym, result_generation, result_actor_rows, result_target_rows "
    "FROM public.delete_user_account(:user_id, :pseudonym)"
)

#: Motivo del aviso `session.revoked`. Propio, no `account_disabled`: a un usuario borrado no se le dice
#: que su cuenta está desactivada. El cliente trata un código desconocido como sesión terminada.
REVOKE_REASON_ACCOUNT_DELETED = "account_deleted"

#: Las sesiones vivas que hay que avisar antes de borrarlas; la usan la consola y la API.
LIVE_SESSIONS_SQL = text("SELECT id FROM session WHERE user_id = :user_id AND revoked_at IS NULL")

#: Marca de «pausada por una cuenta borrada» en `admin_paused_by`. No es NULL (eso sería una pausa sin autor) y
#: no tiene fila en `app_user`, así que el `LEFT JOIN` de `acquisition/queue_pause.py` la pinta como borrada.
#: Vive aquí y no en `acquisition` porque `queue_pause` ya importa `identity` (un ciclo).
DELETED_ACCOUNT_MARKER = uuid.UUID(int=0)

_MARK_PAUSE_AUTHOR_DELETED_SQL = text(
    "UPDATE acquisition_scheduler SET admin_paused_by = :marker WHERE admin_paused_by = :user_id"
)

#: Mismo canal que `SCHEDULER_CHANNEL` de `realtime/listener.py`. Se repite aquí porque `listener` importa medio
#: servidor (acquisition, media, lastfm) y `identity` no debe depender de él. Solo admite payload vacío.
_SCHEDULER_CHANNEL = "melora_scheduler"

# El disparador de la 0066 no mira `admin_paused_by`, así que el aviso lo da este módulo.
_NOTIFY_SCHEDULER_SQL = text("SELECT pg_notify(:channel, :payload)")

_SQLSTATE_USER_MISSING = "ME007"
_SQLSTATE_LAST_OWNER = "ME008"

_LAST_OWNER_MESSAGE = (
    "Esa cuenta es el último Owner, y la instancia no puede "
    "quedarse sin ninguno. Transfiera antes la propiedad."
)


async def mark_scheduler_pause_author_deleted(connection: AsyncConnection, user_id: uuid.UUID) -> None:
    """Marca como borrada la pausa de la cola que hizo la cuenta y avisa al planificador si tocó filas.

    Va ANTES de `delete_private_state`, que borra `user_scheduler_state` y `job_requester`: el worker
    bloquea `acquisition_scheduler` y luego esas tablas, y el orden inverso arriesga un interbloqueo.
    Lo usan el borrado normal y la purga de la reconciliacion: una sola rutina.
    """
    marked = await connection.execute(
        _MARK_PAUSE_AUTHOR_DELETED_SQL, {"user_id": user_id, "marker": DELETED_ACCOUNT_MARKER}
    )
    if marked.rowcount > 0:
        await connection.execute(_NOTIFY_SCHEDULER_SQL, {"channel": _SCHEDULER_CHANNEL, "payload": ""})


async def delete_private_state(connection: AsyncConnection, user_id: uuid.UUID) -> None:
    """Borra lo que hoy cuenta como estado privado del usuario.

    Es lo que declara `USER_SCOPED_TABLES`: sesiones, excepciones de permisos,
    biblioteca, descargas y el vínculo con Last.fm y su vinculación en
    curso (`lastfm_link`, `lastfm_link_pending`: la `sk` y el token cifrados se van
    con el usuario). Los refresh tokens se van por la cascada
    `session -> refresh_token`. Como este recorrido
    sale del registro, una tabla de usuario que se declare allí se borra aquí sin
    tocar este código.

    Los nombres de tabla y columna salen del registro, una constante del
    código; ningún valor de fuera llega a las sentencias.
    """
    for table, user_column in USER_SCOPED_TABLES.items():
        await connection.execute(
            text(f'DELETE FROM "{table}" WHERE "{user_column}" = :user_id'),
            {"user_id": user_id},
        )


def _translate_function_failure(exc: DBAPIError) -> UserDeletionError | None:
    """Traduce el SQLSTATE de `delete_user_account` a un motivo para una persona.

    Devuelve `None` si el fallo no es de la familia `ME0xx` de la función. Sin
    identificadores en el mensaje: acaba en el terminal y en los registros.
    """
    sqlstate = getattr(exc.orig, "sqlstate", None)
    if sqlstate == _SQLSTATE_USER_MISSING:
        return UserDeletionError("No existe ninguna cuenta con ese nombre de usuario.")
    if sqlstate == _SQLSTATE_LAST_OWNER:
        return LastOwnerDeletionError(_LAST_OWNER_MESSAGE)
    return None


async def delete_user_in_transaction(
    connection: AsyncConnection,
    *,
    user_id: uuid.UUID,
    display_name: str,
    role: Role,
    actor: AuditActor,
) -> DeletedUser:
    """Elimina la cuenta dentro de la transacción ya abierta de `connection`.

    Es el núcleo común de la consola (`AuditActor.system()`, `melora_owner`) y de
    la API (actor `user`, `melora_app`). No hace commit ni vacía el diario: eso
    es del llamante, y el diario solo después del commit.

    Orden: `record` estricto de `users.delete` (la
    función SQL exige esa entrada) -> estado privado -> función
    `public.delete_user_account`, que bloquea al usuario, rechaza al último
    Owner, crea el tombstone, seudonimiza la auditoría, borra la fila y escribe
    la fila espejo del diario de seguridad.
    """
    # Actor y `record` estricto: ver el docstring del módulo.
    await record(
        connection,
        AuditEntry(
            action=AuditAction.USERS_DELETE,
            outcome=AuditOutcome.SUCCEEDED,
            actor=actor,
            target_user=AuditTargetUser(user_id=user_id, display_name=display_name, role=role),
            change_summary=ChangeSummary.empty(),
        ),
    )
    # El orden (marcador y aviso, luego estado privado) lo explica `mark_scheduler_pause_author_deleted`.
    await mark_scheduler_pause_author_deleted(connection, user_id)
    await delete_private_state(connection, user_id)
    try:
        row = (
            await connection.execute(
                _DELETE_USER_ACCOUNT_SQL,
                {"user_id": user_id, "pseudonym": generate_pseudonym()},
            )
        ).one()
    except DBAPIError as exc:
        translated = _translate_function_failure(exc)
        if translated is None:
            raise
        raise translated from None
    return DeletedUser(
        pseudonym=row.result_pseudonym,
        audit_rows_as_actor=row.result_actor_rows,
        audit_rows_as_target=row.result_target_rows,
    )


async def _flush_journal_after_commit(engine: AsyncEngine) -> None:
    """Anexa la fila espejo `user_deleted` al diario; un fallo NO deshace el borrado.

    La cuenta ya no existe. La línea queda pendiente y la recoge el vaciado
    periódico de `api`. Solo la clase del error al log: el mensaje puede llevar rutas.
    """
    try:
        await flush(engine, journal_path(security_journal_directory()))
    except Exception as exc:  # noqa: BLE001 - ver docstring
        logger.error("user_deletion.journal_flush_failed error=%s", type(exc).__name__)


async def delete_user(settings: Settings, keyring: Keyring, username: str) -> DeletedUser:
    """Elimina la cuenta de `username` conservando su rastro seudonimizado.

    Envoltorio de consola: usa el rol `melora_owner`, como `create_user`, y el
    actor `system`. `keyring` ya no se usa (el tombstone lo crea la función SQL
    sin cifrar nada aquí); se mantiene la firma por los llamantes.

    Se niega a borrar al último Owner, activo o no: la instancia tiene
    siempre exactamente uno.
    """
    # Los parametros de estas sentencias son datos personales (`user_id`,
    # `display_name`, correo, hash de contrasena) y SQLAlchemy los pega al
    # `str()` de cualquier fallo, que acaba en una traza o en un log
    # `exc.orig` no se toca.
    engine = create_async_engine(
        settings.owner_database_url, poolclass=NullPool, hide_parameters=True
    )
    try:
        async with engine.connect() as connection:
            async with connection.begin():
                # Las claves de personalización van antes de la fila de `app_user`, pero sólo se
                # conoce el `id` por el nombre: se lee sin cerrojo, se toman las claves y se vuelve a leer
                # bloqueando para comprobar que el nombre sigue siendo de la misma cuenta.
                unlocked_id = (
                    await connection.execute(_SELECT_USER_ID_SQL, {"username": username})
                ).scalar_one_or_none()
                if unlocked_id is None:
                    raise UserDeletionError("No existe ninguna cuenta con ese nombre de usuario.")
                try:
                    await acquire_personalization_instance_gate(connection, exclusive=False)
                    await acquire_personalization_user_lock(connection, unlocked_id)
                except PersonalizationLockTimeoutError:
                    raise UserDeletionError(
                        "No se pudo obtener a tiempo el cerrojo de personalización de la cuenta; "
                        "no se ha borrado nada, vuelva a intentarlo."
                    ) from None
                row = (
                    await connection.execute(_SELECT_USER_SQL, {"username": username})
                ).one_or_none()
                if row is None:
                    raise UserDeletionError("No existe ninguna cuenta con ese nombre de usuario.")
                if row.id != unlocked_id:
                    raise UserDeletionError(
                        "La cuenta cambió mientras se preparaba el borrado; no se ha borrado nada, vuelva a intentarlo."
                    )
                user_id: uuid.UUID = row.id
                role = Role(row.role)

                if role is Role.OWNER:
                    other_owners = await connection.scalar(
                        _COUNT_OTHER_OWNERS_SQL, {"user_id": user_id}
                    )
                    if not other_owners:
                        raise LastOwnerDeletionError(_LAST_OWNER_MESSAGE)

                # Antes de borrar: el borrado se lleva las filas de `session`.
                live_sessions = await connection.execute(LIVE_SESSIONS_SQL, {"user_id": user_id})
                session_ids = [session_row["id"] for session_row in live_sessions.mappings()]
                # Actor `system`: la consola no tiene sesión.
                deleted = await delete_user_in_transaction(
                    connection,
                    user_id=user_id,
                    display_name=row.display_name,
                    role=role,
                    actor=AuditActor.system(),
                )
                await notify_sessions_revoked(
                    connection, user_id, session_ids, REVOKE_REASON_ACCOUNT_DELETED
                )
        await _flush_journal_after_commit(engine)
    except SQLAlchemyError as exc:
        # Solo la clase. Un `StatementError` sin traducir nombra la sentencia y
        # la tabla incluso con `hide_parameters`, y el docstring de
        # `cli._delete_user` promete no imprimir nada que identifique la
        # cuenta. Mismo patron que `owner_break_glass._database_failure`.
        raise UserDeletionError(
            "La base de datos rechazó la eliminación "
            f"({type(exc).__name__}); no se ha borrado nada. Revise el log del "
            "servidor."
        ) from None
    finally:
        await engine.dispose()

    return deleted
