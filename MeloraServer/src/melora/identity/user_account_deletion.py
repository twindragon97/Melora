"""Borrar la cuenta de otro usuario desde la API.

Servicio de `DELETE /api/v1/admin/users/{id}`; la ruta sólo traduce HTTP y exige la reautenticación.
El borrado en sí es `user_deletion.delete_user_in_transaction`, común con la consola.

Borrar es expansiva (no se puede deshacer): con el diario caído **no se empieza**.

Una transacción:

1. `FOR UPDATE` de las filas del actor y del objetivo en orden de `id`.
2. Con las filas frescas: actor activo, `users.read`, `users.delete` y las reglas de objetivo.
3. Ids de las sesiones vivas del objetivo, **antes** de que el borrado se las lleve.
4. `delete_user_in_transaction` con el actor real (usuario y sesión: la función SQL exige ambos).
5. `session.revoked` por cada sesión (`pg_notify`, sin claves foráneas: da igual que las filas ya no
   existan; se entrega al confirmar).
6. Commit y, ya fuera, `flush` del diario; si falla, el borrado no se deshace.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Union
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine

from melora.audit.actor_snapshot import load_audit_actor
from melora.identity.account_events_notify import notify_sessions_revoked
from melora.identity.permission_store import PermissionStore, UnknownUserError
from melora.identity.permissions import (
    REASON_MISSING_PERMISSION,
    Permission,
    Role,
    UserAction,
    UserRef,
    can_act_on,
)
from melora.identity.user_deletion import (
    LIVE_SESSIONS_SQL,
    REVOKE_REASON_ACCOUNT_DELETED,
    LastOwnerDeletionError,
    UserDeletionError,
    delete_user_in_transaction,
)
from melora.data.advisory_lock import (
    acquire_personalization_instance_gate,
    acquire_personalization_user_lock,
)
from melora.platform.errors import DatabaseUnavailableError
from melora.platform.security_journal.writer import KindClass

logger = logging.getLogger(__name__)

_LOCK_USER_SQL = text("SELECT id, role, status, display_name FROM app_user WHERE id = :user_id FOR UPDATE")


@dataclass(frozen=True, slots=True)
class UserDeleted:
    pass


@dataclass(frozen=True, slots=True)
class TargetNotVisible:
    """No existe, o el actor no podría verlo (`users.read`): no se distingue un caso del otro."""


@dataclass(frozen=True, slots=True)
class ActionDenied:
    """Una regla de objetivo o el permiso. `reason` es un código estable de `identity/permissions.py`."""

    reason: str


@dataclass(frozen=True, slots=True)
class LastOwner:
    """La función SQL rechazó el borrado por ser el último Owner; no se tocó nada."""


@dataclass(frozen=True, slots=True)
class JournalUnavailable:
    """Borrar es expansiva y el diario no está disponible; no se tocó nada."""


@dataclass(frozen=True, slots=True)
class DeletionRefused:
    """La función SQL rechazó el borrado por una comprobación de integridad (`ME009`-`ME013`).

    No es un fallo transitorio: reintentar fallará igual (p. ej. una tabla privada sin vaciar). Se
    distingue de una base caída para no pedir al cliente que reintente. `sqlstate` es un código fijo
    de la función, sin identificadores, y es lo único que se registra.
    """

    sqlstate: str


UserDeletionResult = Union[
    UserDeleted, TargetNotVisible, ActionDenied, LastOwner, JournalUnavailable, DeletionRefused
]

# Comprobaciones de integridad de `delete_user_account` (migración 0064).
_INTEGRITY_REFUSAL_SQLSTATES = frozenset({"ME009", "ME010", "ME011", "ME012", "ME013"})


class UserDeletionService:
    """Una instancia por proceso `api`. Inyección del diario como en `UserStatusService`."""

    def __init__(
        self,
        *,
        engine: AsyncEngine,
        permission_store: PermissionStore,
        journal_preflight: Callable[[KindClass], Exception | None],
        journal_flush: Callable[[], Awaitable[object]],
    ) -> None:
        self._engine = engine
        self._permission_store = permission_store
        self._journal_preflight = journal_preflight
        self._journal_flush = journal_flush

    async def delete(self, *, actor_id: UUID, session_id: UUID, target_id: UUID) -> UserDeletionResult:
        if self._journal_failed():
            return JournalUnavailable()
        try:
            result = await self._transaction(actor_id=actor_id, session_id=session_id, target_id=target_id)
        except LastOwnerDeletionError:
            return LastOwner()
        except UserDeletionError:
            # ME007 (el usuario no existe): hoy no se alcanza porque la fila está bloqueada, pero
            # un reordenamiento no debe dejarlo escapar como un 500 sin tratar.
            return TargetNotVisible()
        except DBAPIError as exc:
            sqlstate = getattr(exc.orig, "sqlstate", None)
            if sqlstate in _INTEGRITY_REFUSAL_SQLSTATES:
                return DeletionRefused(sqlstate)
            raise DatabaseUnavailableError(
                "No se pudo borrar la cuenta: la base de datos no respondió."
            ) from exc
        except (OSError, SQLAlchemyError) as exc:
            raise DatabaseUnavailableError(
                "No se pudo borrar la cuenta: la base de datos no respondió."
            ) from exc
        if isinstance(result, UserDeleted):
            await self._flush_journal()
        return result

    async def _transaction(self, *, actor_id: UUID, session_id: UUID, target_id: UUID) -> UserDeletionResult:
        async with self._engine.connect() as connection:
            async with connection.begin():
                # Los cerrojos de personalización del objetivo van antes que cualquier fila de
                # `app_user`: el worker toma la 16 y luego escribe filas que referencian `app_user` (la FK la
                # bloquea en modo compartido), y el orden inverso es un ciclo.
                await acquire_personalization_instance_gate(connection, exclusive=False)
                await acquire_personalization_user_lock(connection, target_id)
                # Filas de `app_user` en orden de `id`.
                locked = {}
                for user_id in sorted({actor_id, target_id}):
                    locked[user_id] = (
                        await connection.execute(_LOCK_USER_SQL, {"user_id": user_id})
                    ).mappings().first()
                actor_row, target_row = locked[actor_id], locked[target_id]

                denial = await self._denial(connection, actor_id, actor_row, target_id, target_row)
                if denial is not None:
                    return denial

                live_sessions = await connection.execute(LIVE_SESSIONS_SQL, {"user_id": target_id})
                session_ids = [row["id"] for row in live_sessions.mappings()]
                actor = await load_audit_actor(connection, user_id=actor_id, session_id=session_id)
                # `LastOwnerDeletionError` sale del `begin()` y deshace la transacción entera (ni `record`
                # ni el estado privado quedan); `delete` la convierte en `LastOwner`.
                await delete_user_in_transaction(
                    connection,
                    user_id=target_id,
                    display_name=target_row["display_name"],
                    role=Role(target_row["role"]),
                    actor=actor,
                )
                await notify_sessions_revoked(
                    connection, target_id, session_ids, REVOKE_REASON_ACCOUNT_DELETED
                )
                return UserDeleted()

    async def _denial(
        self,
        connection: object,
        actor_id: UUID,
        actor_row: object,
        target_id: UUID,
        target_row: object,
    ) -> TargetNotVisible | ActionDenied | None:
        """Permiso y reglas de objetivo con las filas ya bloqueadas (mismo orden que `UserStatusService`)."""
        if actor_row is None or actor_row["status"] != "active":  # type: ignore[index]
            return ActionDenied(REASON_MISSING_PERMISSION)
        if target_row is None:
            return TargetNotVisible()
        actor_role = Role(actor_row["role"])  # type: ignore[index]
        try:
            effective = (
                await self._permission_store.load(actor_id, actor_role, connection=connection)  # type: ignore[arg-type]
            ).permissions
        except UnknownUserError:
            return ActionDenied(REASON_MISSING_PERMISSION)
        if Permission.USERS_READ not in effective:
            return TargetNotVisible()

        # `can_act_on` es la regla de jerarquía que `compute_user_actions` también aplica a `delete`; se usa
        # directamente porque aquí se decide una acción concreta, no la lista de acciones de la ficha.
        decision = can_act_on(
            UserRef(id=actor_id, role=actor_role),
            UserRef(id=target_id, role=Role(target_row["role"])),  # type: ignore[index]
            UserAction.DELETE,
            target_disabled=target_row["status"] == "disabled",  # type: ignore[index]
        )
        if not decision.allowed:
            assert decision.reason is not None  # toda denegación lleva motivo
            return ActionDenied(decision.reason)
        if Permission.USERS_DELETE not in effective:
            return ActionDenied(REASON_MISSING_PERMISSION)
        return None

    def _journal_failed(self) -> bool:
        try:
            return self._journal_preflight(KindClass.EXPANSIVE) is not None
        except Exception:  # noqa: BLE001 - la clase expansiva lo lanza; un llavero que no carga es un fallo del diario
            return True

    async def _flush_journal(self) -> None:
        try:
            await self._journal_flush()
        except Exception as exc:  # noqa: BLE001 - el borrado ya está hecho; sólo la clase al log
            logger.error("admin.users.delete: vaciado del diario fallido error=%s", type(exc).__name__)
