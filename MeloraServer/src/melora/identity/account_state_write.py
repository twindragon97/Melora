"""La escritura de estado y de rol de `app_user`, compartida por los servicios y por la reaplicacion de restauracion.

ADR-0004 §8.5: la reconciliacion reaplica con la misma rutina que el servicio, porque dos que deban hacer lo mismo
divergen. Aqui vive SOLO la escritura; el bloqueo de la fila, el diario, la auditoria, las revocaciones y los avisos
son de cada llamador (los servicios los hacen todos; la reconciliacion no hace ninguno, la audita una vez en el paso 8).

Subir `permissions_version` es parte de la escritura: cualquier sesion que sobreviva ve el cambio.
"""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from melora.identity.permissions import Permission

UPDATE_STATUS_SQL = text(
    "UPDATE app_user SET status = :status, permissions_version = permissions_version + 1, "
    "updated_at = :now WHERE id = :user_id"
)
UPDATE_ROLE_SQL = text(
    "UPDATE app_user SET role = :role, permissions_version = permissions_version + 1, "
    "updated_at = :now WHERE id = :user_id"
)


# Sin `ON CONFLICT DO UPDATE`: la 0060 sólo concede INSERT y DELETE. Retirar = borrar la fila previa y poner la
# retirada; devolver = borrar. Seguro porque la fila del usuario está bloqueada (servicio) o la reconciliación es la
# única que escribe (paso 4b). El INSERT no nombra `granted`: la 0061 sólo concede INSERT sobre
# (user_id, permission, created_at) y la columna vale false por defecto.
DELETE_GRANT_SQL = text("DELETE FROM user_permission_grant WHERE user_id = :user_id AND permission = :permission")
INSERT_REVOCATION_SQL = text(
    "INSERT INTO user_permission_grant (user_id, permission, created_at) VALUES (:user_id, :permission, :now)"
)
BUMP_VERSION_SQL = text(
    "UPDATE app_user SET permissions_version = permissions_version + 1, updated_at = :now WHERE id = :user_id"
)


async def write_permission_diff(
    connection: AsyncConnection,
    user_id: UUID,
    revoke: frozenset[Permission],
    restore: frozenset[Permission],
    now: datetime,
) -> None:
    """Retira los de `revoke`, devuelve los de `restore` (borrar la excepcion) y sube `permissions_version`."""
    for permission in sorted(revoke | restore):
        await connection.execute(DELETE_GRANT_SQL, {"user_id": user_id, "permission": permission.value})
    for permission in sorted(revoke):
        await connection.execute(
            INSERT_REVOCATION_SQL, {"user_id": user_id, "permission": permission.value, "now": now}
        )
    await connection.execute(BUMP_VERSION_SQL, {"now": now, "user_id": user_id})


async def write_account_status(connection: AsyncConnection, user_id: UUID, status: str, now: datetime) -> None:
    await connection.execute(UPDATE_STATUS_SQL, {"status": status, "now": now, "user_id": user_id})


async def write_role(connection: AsyncConnection, user_id: UUID, role: str, now: datetime) -> None:
    await connection.execute(UPDATE_ROLE_SQL, {"role": role, "now": now, "user_id": user_id})
