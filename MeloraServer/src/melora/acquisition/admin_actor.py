"""Relectura del actor admin dentro de la transacción de una escritura (M24c-2/M24c-3).

La guarda de la ruta lee el permiso en otra conexión; en el hueco hasta la escritura el Owner pudo
desactivar o degradar al actor. Aquí se bloquea su fila `app_user` (`FOR UPDATE`) y se vuelve a
comprobar estado y permiso en la misma conexión. Orden de locks de M24a: `app_user` primero y
después lo que cada escritura bloquee.
"""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from melora.identity.permission_store import ACTIVE_STATUS, PermissionStore, UnknownUserError
from melora.identity.permissions import Permission, Role, has_permission

_LOCK_ACTOR_SQL = text("SELECT role, status FROM app_user WHERE id = :user_id FOR UPDATE")


async def require_active_with(
    connection: AsyncConnection,
    permission_store: PermissionStore,
    actor_user_id: UUID,
    permission: Permission,
    denied_error: type[Exception],
) -> None:
    """Lanza `denied_error` si el actor no existe, no está activo o no tiene `permission`.

    Cada servicio pasa su propia excepción de dominio para que su ruta la traduzca a 403 con el
    permiso que ella exige.
    """
    actor_row = (
        await connection.execute(_LOCK_ACTOR_SQL, {"user_id": actor_user_id})
    ).mappings().first()
    if actor_row is None or actor_row["status"] != ACTIVE_STATUS:
        raise denied_error
    try:
        effective = await permission_store.load(
            actor_user_id, Role(actor_row["role"]), connection=connection
        )
    except UnknownUserError as exc:
        raise denied_error from exc
    if not has_permission(effective.permissions, permission):
        raise denied_error
