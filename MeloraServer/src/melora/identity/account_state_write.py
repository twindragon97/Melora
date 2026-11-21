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

UPDATE_STATUS_SQL = text(
    "UPDATE app_user SET status = :status, permissions_version = permissions_version + 1, "
    "updated_at = :now WHERE id = :user_id"
)
UPDATE_ROLE_SQL = text(
    "UPDATE app_user SET role = :role, permissions_version = permissions_version + 1, "
    "updated_at = :now WHERE id = :user_id"
)


async def write_account_status(connection: AsyncConnection, user_id: UUID, status: str, now: datetime) -> None:
    await connection.execute(UPDATE_STATUS_SQL, {"status": status, "now": now, "user_id": user_id})


async def write_role(connection: AsyncConnection, user_id: UUID, role: str, now: datetime) -> None:
    await connection.execute(UPDATE_ROLE_SQL, {"role": role, "now": now, "user_id": user_id})
