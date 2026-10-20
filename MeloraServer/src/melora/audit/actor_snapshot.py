"""La instantánea de actor de ADR-0006 §13.1: nombre y rol **en este momento**.

Está aquí y no en cada escritor porque no hay una segunda forma correcta de
construirla: la entrada debe conservar el rol que el actor tenía cuando actuó,
no el que tenga cuando alguien la lea.
"""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from melora.audit.entry import AuditActor
from melora.identity.permissions import Role

_SELECT_ACTOR_SNAPSHOT_SQL = text("SELECT display_name, role FROM app_user WHERE id = :user_id")


async def load_audit_actor(
    connection: AsyncConnection, *, user_id: UUID, session_id: UUID | None
) -> AuditActor:
    snapshot = (
        await connection.execute(_SELECT_ACTOR_SNAPSHOT_SQL, {"user_id": user_id})
    ).mappings().one()
    return AuditActor.user(
        user_id=user_id,
        display_name=snapshot["display_name"],
        role=Role(snapshot["role"]),
        session_id=session_id,
    )
