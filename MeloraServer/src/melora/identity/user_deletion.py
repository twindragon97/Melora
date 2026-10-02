"""Eliminación de un usuario desde la consola del servidor (ADR-0006 §13.3).

Es el camino de consola, igual que `create_user` lo es del alta: M24a trae los
permisos, la API y la pantalla; esto es la vía soportada mientras tanto. Y es
necesario ya porque la migración 0007 puso `ON DELETE RESTRICT` en las claves
foráneas de `audit_event`: eliminar a un usuario con rastro **falla** salvo que
se haga en el único orden seguro, que es lo que implementa este módulo.

## El orden, y por qué no admite otro

Todo en **una** transacción, en este orden (§13.3):

1. escribir la entrada `users.delete` con el usuario como objetivo;
2. obtener o crear el tombstone;
3. `pseudonymize_audit`;
4. borrar el estado privado del usuario y la fila de usuario.

Si se invierte (3) y (4), el borrado choca con las claves foráneas `RESTRICT`:
el esquema avisa de que el orden es erróneo en vez de dejar referencias
colgantes o borrar auditoría en cascada. Si la transacción falla en cualquier
punto, no queda nada a medias: ni usuario borrado sin rastro ni rastro
seudonimizado de un usuario que sigue existiendo.

## Auditoría estricta

Usa `record`, no `best_effort_audit`. Es una eliminación administrativa, justo
lo que `audit/store.py` dice que no debe heredar la tolerancia por defecto: si
el rastro no se puede escribir, el usuario no se borra.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, create_async_engine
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
from melora.audit.tombstone import obtain_tombstone, pseudonymize_audit
from melora.data.user_scoped_tables import USER_SCOPED_TABLES
from melora.identity.permissions import Role
from melora.platform.config import Settings
from melora.platform.keyring import Keyring


class UserDeletionError(Exception):
    """Una eliminación que no se puede hacer, con un motivo para una persona.

    Nunca lleva un identificador de usuario en el mensaje: acaba en el
    terminal y en los registros.
    """


@dataclass(frozen=True, slots=True)
class DeletedUser:
    """El resultado de una eliminación. Solo el seudónimo, que es seguro de mostrar."""

    pseudonym: str
    audit_rows_as_actor: int
    audit_rows_as_target: int


# `FOR UPDATE`: el usuario queda bloqueado hasta el final de la transacción, de
# modo que ni un cambio de rol ni de estado concurrente invalidan la
# comprobación del último Owner entre que se hace y se borra.
_SELECT_USER_SQL = text(
    "SELECT id, display_name, role, status FROM app_user "
    "WHERE lower(username) = lower(:username) FOR UPDATE"
)

_COUNT_OTHER_ACTIVE_OWNERS_SQL = text(
    "SELECT count(*) FROM app_user "
    "WHERE role = 'owner' AND status = 'active' AND id <> :user_id"
)


async def _delete_private_state(connection: AsyncConnection, user_id: uuid.UUID) -> None:
    """Borra lo que hoy cuenta como estado privado del usuario.

    Hoy son las sesiones y las excepciones de permisos
    (`USER_SCOPED_TABLES`); los refresh tokens se van por la cascada
    `session -> refresh_token`. No hay biblioteca, playlists ni Last.fm todavía,
    así que no hay nada más que borrar. La lista completa que hereda M24a es la
    de D-24; como este recorrido sale del registro, una tabla de usuario que se
    declare allí se borra aquí sin tocar este código.

    Los nombres de tabla y columna salen del registro, una constante del
    código; ningún valor de fuera llega a las sentencias.
    """
    for table, user_column in USER_SCOPED_TABLES.items():
        await connection.execute(
            text(f'DELETE FROM "{table}" WHERE "{user_column}" = :user_id'),
            {"user_id": user_id},
        )


async def delete_user(settings: Settings, keyring: Keyring, username: str) -> DeletedUser:
    """Elimina la cuenta de `username` conservando su rastro seudonimizado.

    Usa el rol `melora_owner`, como `create_user`: es una operación de
    operador. El camino por `melora_app` (el de M24a) también funciona; las
    pruebas lo ejercitan para demostrar que sus privilegios bastan.

    Se niega a borrar al último Owner activo (D-24: la instancia tiene siempre
    exactamente uno, y no hay aún transferencia).
    """
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            async with connection.begin():
                row = (
                    await connection.execute(_SELECT_USER_SQL, {"username": username})
                ).one_or_none()
                if row is None:
                    raise UserDeletionError("No existe ninguna cuenta con ese nombre de usuario.")
                user_id: uuid.UUID = row.id
                role = Role(row.role)

                if role is Role.OWNER and row.status == "active":
                    other_active_owners = await connection.scalar(
                        _COUNT_OTHER_ACTIVE_OWNERS_SQL, {"user_id": user_id}
                    )
                    if not other_active_owners:
                        raise UserDeletionError(
                            "Esa cuenta es el último Owner activo, y la instancia no puede "
                            "quedarse sin uno (D-24). Transfiera antes la propiedad."
                        )

                # Actor `system`: la consola no tiene sesión. `record` y no
                # `best_effort_audit`: ver el docstring del módulo.
                await record(
                    connection,
                    AuditEntry(
                        action=AuditAction.USERS_DELETE,
                        outcome=AuditOutcome.SUCCEEDED,
                        actor=AuditActor.system(),
                        target_user=AuditTargetUser(
                            user_id=user_id, display_name=row.display_name, role=role
                        ),
                        change_summary=ChangeSummary.empty(),
                    ),
                )
                tombstone = await obtain_tombstone(connection, keyring, user_id)
                pseudonymized = await pseudonymize_audit(connection, tombstone, user_id=user_id)
                await _delete_private_state(connection, user_id)
                await connection.execute(
                    text("DELETE FROM app_user WHERE id = :user_id"), {"user_id": user_id}
                )
    finally:
        await engine.dispose()

    return DeletedUser(
        pseudonym=tombstone.pseudonym,
        audit_rows_as_actor=pseudonymized.actor_rows,
        audit_rows_as_target=pseudonymized.target_rows,
    )
