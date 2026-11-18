"""Descartar o restaurar un par de candidatos a duplicado, de pistas o de artistas (M24d S6b, S12-5; spec §2.5).

Los dos son idempotentes: sin cambio real no hay escritura ni auditoría. El servidor ordena el par
(`low_id < high_id`, lo exige el CHECK de 0070). La tabla no tiene FK a `track` ni a `artist`, así que la
existencia de los dos elementos se comprueba aquí. Se audita como recurso el par `low:high`, sin
resumen: nunca ids de usuario ni recuentos (D-363.4).
"""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine

from melora.acquisition.admin_actor import require_active_with
from melora.audit.actor_snapshot import load_audit_actor
from melora.audit.entry import (
    AuditAction,
    AuditEntry,
    AuditOutcome,
    AuditResource,
    AuditResourceType,
    ChangeSummary,
)
from melora.audit.store import record
from melora.catalog.track_merge import MergeBusyError, is_busy, sqlstate_of
from melora.identity.permission_store import PermissionStore
from melora.identity.permissions import Permission
from melora.platform.errors import DatabaseUnavailableError

_SET_LOCK_TIMEOUT = text("SET LOCAL lock_timeout = '5s'")
# El nombre de la tabla no puede ser parámetro: una sentencia por clase, elegida por `kind`.
_COUNT_SQL_BY_KIND = {
    "track": text("SELECT count(*) FROM track WHERE id = ANY(:ids)"),
    "artist": text("SELECT count(*) FROM artist WHERE id = ANY(:ids)"),
}
_RESOURCE_TYPE_BY_KIND = {"track": AuditResourceType.TRACK, "artist": AuditResourceType.ARTIST}
_DISMISS_SQL = text(
    "INSERT INTO catalog_duplicate_dismissal (kind, low_id, high_id, dismissed_by_user_id, dismissed_at) "
    "VALUES (:kind, :low, :high, :actor, now()) ON CONFLICT DO NOTHING RETURNING low_id"
)
_UNDISMISS_SQL = text(
    "DELETE FROM catalog_duplicate_dismissal "
    "WHERE kind = :kind AND low_id = :low AND high_id = :high RETURNING low_id"
)


class DuplicateDismissalDeniedError(Exception):
    """El actor, ya con su fila bloqueada, no está activo o perdió `catalog.correct`."""


class TrackNotFoundError(Exception):
    """Alguna de las dos pistas no existe."""


class SameTrackError(ValueError):
    """Las dos ids son la misma."""


class DuplicateDismissal:
    def __init__(self, engine: AsyncEngine, permission_store: PermissionStore) -> None:
        self._engine = engine
        self._permission_store = permission_store

    async def dismiss(
        self,
        *,
        actor_user_id: UUID,
        actor_session_id: UUID,
        a_id: UUID,
        b_id: UUID,
        kind: str,
    ) -> None:
        await self._change(actor_user_id, actor_session_id, a_id, b_id, kind, dismiss=True)

    async def undismiss(
        self,
        *,
        actor_user_id: UUID,
        actor_session_id: UUID,
        a_id: UUID,
        b_id: UUID,
        kind: str,
    ) -> None:
        await self._change(actor_user_id, actor_session_id, a_id, b_id, kind, dismiss=False)

    async def _change(
        self,
        actor_user_id: UUID,
        actor_session_id: UUID,
        a_id: UUID,
        b_id: UUID,
        kind: str,
        *,
        dismiss: bool,
    ) -> None:
        if kind not in _COUNT_SQL_BY_KIND:
            raise ValueError(f"kind desconocido: {kind}")
        if a_id == b_id:
            raise SameTrackError(str(a_id))
        low, high = sorted((a_id, b_id), key=lambda track_id: track_id.bytes)
        try:
            async with self._engine.connect() as connection:
                async with connection.begin():
                    await connection.execute(_SET_LOCK_TIMEOUT)
                    await require_active_with(
                        connection,
                        self._permission_store,
                        actor_user_id,
                        Permission.CATALOG_CORRECT,
                        DuplicateDismissalDeniedError,
                    )
                    existing = (
                        await connection.execute(_COUNT_SQL_BY_KIND[kind], {"ids": [low, high]})
                    ).scalar_one()
                    if existing != 2:
                        raise TrackNotFoundError(f"{low}:{high}")
                    if dismiss:
                        changed = await connection.execute(
                            _DISMISS_SQL, {"kind": kind, "low": low, "high": high, "actor": actor_user_id}
                        )
                    else:
                        changed = await connection.execute(
                            _UNDISMISS_SQL, {"kind": kind, "low": low, "high": high}
                        )
                    if changed.first() is None:
                        return
                    actor = await load_audit_actor(
                        connection, user_id=actor_user_id, session_id=actor_session_id
                    )
                    await record(
                        connection,
                        AuditEntry(
                            action=(
                                AuditAction.CATALOG_DUPLICATE_DISMISSED
                                if dismiss
                                else AuditAction.CATALOG_DUPLICATE_UNDISMISSED
                            ),
                            outcome=AuditOutcome.SUCCEEDED,
                            actor=actor,
                            resource=AuditResource(_RESOURCE_TYPE_BY_KIND[kind], f"{low}:{high}"),
                            change_summary=ChangeSummary.empty(),
                        ),
                    )
        except (OSError, SQLAlchemyError) as exc:
            if is_busy(exc):
                # Mismo estado y misma respuesta que el merge (`merge.busy`): ocupado, reintenta; no un 503.
                raise MergeBusyError(sqlstate_of(exc)) from None
            raise DatabaseUnavailableError(
                "No se pudo cambiar el descarte: la base de datos no respondió o no se pudo auditar."
            ) from exc
