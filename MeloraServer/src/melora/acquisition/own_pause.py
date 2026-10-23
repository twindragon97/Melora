"""Pausa propia de la cola: "Pausar todo" / "Reanudar todo" (M15 S7a1; ADR-0028 §1, §2.5).

Pausar: clave 5 -> solicitudes `active` del usuario (`ORDER BY job_id FOR UPDATE`,
luego `state = 'paused'`) -> su fila `user_scheduler_state` (`paused_at = now()`).
Reanudar es lo simétrico. Pausar ya pausado o reanudar sin pausa no escribe ni
toma la clave 5: devuelve la `version` actual.

La fila `user_scheduler_state` la crea el disparador de alta de `app_user` (0035)
y el rol de la aplicación no puede insertarla; si faltara, se trata como "no
pausado" y no se escribe nada (no hay a quién pausar que el sistema conozca).

La `version` de descargas la sube el disparador diferido de 0035 al confirmar, así
que se lee después del `COMMIT`. Sin HTTP (S7a2) ni despertar al drenador (S7a3):
`PauseResult.wrote` es el punto de enganche para que reanudar lo despierte.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from melora.acquisition import store
from melora.data.versioned_read import read_download_version
from melora.platform.errors import DatabaseUnavailableError

_READ_PAUSED_SQL = text(
    "SELECT paused_at IS NOT NULL AS is_paused FROM user_scheduler_state WHERE user_id = :user_id"
)

_LOCK_REQUESTERS_SQL = text(
    "SELECT id FROM job_requester "
    "WHERE user_id = :user_id AND state = :from_state ORDER BY job_id FOR UPDATE"
)

_SET_REQUESTERS_STATE_SQL = text(
    "UPDATE job_requester SET state = :to_state "
    "WHERE user_id = :user_id AND state = :from_state"
)

_PAUSE_USER_SQL = text(
    "UPDATE user_scheduler_state SET paused_at = now() WHERE user_id = :user_id"
)

_RESUME_USER_SQL = text(
    "UPDATE user_scheduler_state SET paused_at = NULL WHERE user_id = :user_id"
)


@dataclass(frozen=True, slots=True)
class PauseResult:
    paused_by_you: bool
    version: int
    #: `True` si esta llamada cambió algo; reanudar con `wrote` es cuando S7a3
    #: despierta al drenador.
    wrote: bool


async def read_is_paused(connection: AsyncConnection, *, user_id: uuid.UUID) -> bool | None:
    """`None` si el usuario no tiene fila `user_scheduler_state`."""
    return await connection.scalar(_READ_PAUSED_SQL, {"user_id": user_id})


async def move_requesters(
    connection: AsyncConnection, *, user_id: uuid.UUID, from_state: str, to_state: str
) -> None:
    """Bloquea las solicitudes propias en `from_state` por `job_id` y las pasa a `to_state`."""
    await connection.execute(_LOCK_REQUESTERS_SQL, {"user_id": user_id, "from_state": from_state})
    await connection.execute(
        _SET_REQUESTERS_STATE_SQL,
        {"user_id": user_id, "from_state": from_state, "to_state": to_state},
    )


class OwnPauseService:
    def __init__(self, *, engine: AsyncEngine) -> None:
        self._engine = engine

    async def pause(self, *, user_id: uuid.UUID) -> PauseResult:
        """Pausa todo lo del usuario. `DatabaseUnavailableError` si falla la base."""
        return await self._set_paused(user_id=user_id, target_paused=True)

    async def resume(self, *, user_id: uuid.UUID) -> PauseResult:
        """Reanuda todo lo del usuario. `DatabaseUnavailableError` si falla la base."""
        return await self._set_paused(user_id=user_id, target_paused=False)

    async def _set_paused(self, *, user_id: uuid.UUID, target_paused: bool) -> PauseResult:
        try:
            async with self._engine.begin() as connection:
                wrote = await self._apply(connection, user_id=user_id, target_paused=target_paused)
            async with self._engine.connect() as connection:
                version = await read_download_version(connection, user_id=user_id)
        except SQLAlchemyError as exc:
            raise DatabaseUnavailableError("No se pudo cambiar la pausa de las descargas.") from exc
        return PauseResult(paused_by_you=target_paused, version=version, wrote=wrote)

    async def _apply(
        self, connection: AsyncConnection, *, user_id: uuid.UUID, target_paused: bool
    ) -> bool:
        """`True` si escribió. Lectura previa sin clave para que el caso idempotente
        no la tome; se repite bajo la clave 5 porque otra petición propia pudo
        cambiar el estado entre medias.
        """
        if await read_is_paused(connection, user_id=user_id) in (None, target_paused):
            return False
        await store.lock_active_request_quota(connection, user_id=user_id)
        if await read_is_paused(connection, user_id=user_id) in (None, target_paused):
            return False
        from_state, to_state = ("active", "paused") if target_paused else ("paused", "active")
        await move_requesters(
            connection, user_id=user_id, from_state=from_state, to_state=to_state
        )
        await connection.execute(
            _PAUSE_USER_SQL if target_paused else _RESUME_USER_SQL, {"user_id": user_id}
        )
        return True
