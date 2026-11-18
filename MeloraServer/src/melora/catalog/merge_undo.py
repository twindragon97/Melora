"""Deshacer un merge de pistas o de artistas (M24d S7b, spec m24d-merge §2.7, §3.2 y §4.5).

Misma forma que `track_merge` (y `artist_merge`): una transaccion y una conexion; (1) `lock_timeout` y permiso; (2) se lee el merge
(si no existe, `404` antes de auditar); (3) se escribe la auditoria `catalog.<kind>.merge_undone` —la accion sale
del `kind` del merge leido, `_UNDO_ACTION_BY_KIND`, porque es la que la funcion exige— con `resource_id =
merge_id`, que `catalog_undo_merge` exige (H2); (4) se llama a la funcion, que bloquea las filas (pistas o artistas) ella misma. Si algo
falla se deshace todo.

Aqui viven tambien los dos predicados de bloqueo (`later_merge`, `audio_changed`) como SQL sobre `catalog_merge`
(alias `m`): los usa el registro (S8) para decidir `can_undo` y esta ruta para decir **que** merge bloquea. Son la
transcripcion literal de los de 0072 y no pueden discrepar de ellos: si el registro ofreciera «Undo» donde la
funcion responde `P0M01`/`P0M02`, el admin pulsaria un boton que falla. Ninguno lee `catalog_merge_moved_row`
(`melora_app` no tiene privilegio sobre esa tabla).

Los `SQLSTATE` de dominio (`P0M01`/`P0M02`/`P0M03`) se traducen aqui; el resto (`P0M10`, `P0M21`, `P0M23`,
`P0M20`, `55P03`, `40P01`) los traduce `track_merge._translate`, la misma tabla de §3.2. Nunca se registra ni se
devuelve el mensaje de PostgreSQL (H8).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Literal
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
    CatalogKind,
    ChangeSummary,
)
from melora.audit.store import record
from melora.catalog.track_merge import TrackMergeDeniedError, _translate, sqlstate_of
from melora.identity.permission_store import PermissionStore
from melora.identity.permissions import Permission
from melora.platform.errors import DatabaseUnavailableError

UndoBlockReason = Literal["later_merge", "audio_changed", "already_undone"]

#: Los merges posteriores que dependen de `m` (0072, paso 5): vivos, **del mismo `kind`** (`later.kind = m.kind`), y (1) mismo superviviente y
#: posteriores en `(merged_at, id)`, o (2) el que se llevo al superviviente de `m`, **sin comparar fechas**.
#: Sin la rama 2, tras A->B y B->C el registro ofreceria deshacer A->B, cuyo undo responde 409.
LATER_MERGE_CONDITION_SQL = (
    "later.undone_at IS NULL AND later.kind = m.kind AND later.id <> m.id "
    "AND ((later.survivor_id = m.survivor_id AND (later.merged_at, later.id) > (m.merged_at, m.id)) "
    "     OR later.absorbed_id = m.survivor_id)"
)
LATER_MERGE_SQL = f"EXISTS (SELECT 1 FROM catalog_merge later WHERE {LATER_MERGE_CONDITION_SQL})"

#: §4.3: algun asset que el merge dejo en la superviviente ya no tiene fila `track_asset` con ella.
AUDIO_CHANGED_SQL = (
    "EXISTS (SELECT 1 FROM unnest(m.audio_asset_ids) AS a(asset_id) "
    "        WHERE NOT EXISTS (SELECT 1 FROM track_asset ta "
    "                          WHERE ta.track_id = m.survivor_id AND ta.asset_id = a.asset_id))"
)

_SET_LOCK_TIMEOUT = text("SET LOCAL lock_timeout = '5s'")
_READ_MERGE_SQL = text("SELECT kind, absorbed_id, survivor_id FROM public.catalog_merge WHERE id = :merge_id")
_UNDO_SQL = text("SELECT public.catalog_undo_merge(CAST(:merge_id AS uuid))")
_READ_UNDONE_AT_SQL = text("SELECT undone_at FROM public.catalog_merge WHERE id = :merge_id")
_BLOCKING_MERGE_SQL = text(
    "SELECT later.id FROM catalog_merge m JOIN catalog_merge later ON "
    f"{LATER_MERGE_CONDITION_SQL} WHERE m.id = :merge_id ORDER BY later.merged_at, later.id LIMIT 1"
)

# `catalog_undo_merge` (0074) exige en la misma transaccion la fila `'catalog.' || kind || '.merge_undone'`: con otra
# accion responde `P0M20`. Un `kind` fuera de este mapa es un `404`, no un 500.
_UNDO_ACTION_BY_KIND: dict[str, AuditAction] = {
    CatalogKind.TRACK: AuditAction.CATALOG_TRACK_MERGE_UNDONE,
    CatalogKind.ARTIST: AuditAction.CATALOG_ARTIST_MERGE_UNDONE,
}

_BLOCK_REASON_BY_SQLSTATE: dict[str, UndoBlockReason] = {
    "P0M01": "later_merge",
    "P0M02": "audio_changed",
    "P0M03": "already_undone",
}


class MergeNotFoundError(Exception):
    """No hay un merge (de pistas o de artistas) con ese id."""


class MergeUndoBlockedError(Exception):
    """La funcion rechazo deshacer: es un motivo de dominio, no un fallo."""

    def __init__(self, reason: UndoBlockReason, blocking_merge_id: UUID | None) -> None:
        super().__init__(reason)
        self.reason = reason
        self.blocking_merge_id = blocking_merge_id


@dataclass(frozen=True, slots=True)
class UndoResult:
    merge_id: UUID
    undone_at: datetime


class MergeUndo:
    def __init__(self, engine: AsyncEngine, permission_store: PermissionStore) -> None:
        self._engine = engine
        self._permission_store = permission_store

    async def undo(self, *, actor_user_id: UUID, actor_session_id: UUID, merge_id: UUID) -> UndoResult:
        try:
            async with self._engine.connect() as connection:
                async with connection.begin():
                    await connection.execute(_SET_LOCK_TIMEOUT)
                    await require_active_with(
                        connection,
                        self._permission_store,
                        actor_user_id,
                        Permission.CATALOG_CORRECT,
                        TrackMergeDeniedError,
                    )
                    merge = (await connection.execute(_READ_MERGE_SQL, {"merge_id": merge_id})).first()
                    if merge is None or merge.kind not in _UNDO_ACTION_BY_KIND:
                        raise MergeNotFoundError(str(merge_id))
                    actor = await load_audit_actor(
                        connection, user_id=actor_user_id, session_id=actor_session_id
                    )
                    await record(
                        connection,
                        AuditEntry(
                            action=_UNDO_ACTION_BY_KIND[merge.kind],
                            outcome=AuditOutcome.SUCCEEDED,
                            actor=actor,
                            resource=AuditResource(AuditResourceType.CATALOG_MERGE, str(merge_id)),
                            change_summary=ChangeSummary.catalog_merged(
                                merge_id, CatalogKind(merge.kind), merge.absorbed_id, merge.survivor_id
                            ),
                        ),
                    )
                    await connection.execute(_UNDO_SQL, {"merge_id": str(merge_id)})
                    undone_at = (await connection.execute(_READ_UNDONE_AT_SQL, {"merge_id": merge_id})).scalar_one()
        except SQLAlchemyError as exc:
            reason = _BLOCK_REASON_BY_SQLSTATE.get(sqlstate_of(exc) or "")
            if reason is not None:
                blocking = await self._blocking_merge_id(merge_id) if reason == "later_merge" else None
                raise MergeUndoBlockedError(reason, blocking) from None
            translated = _translate(exc)
            # Solo el error generico conserva la causa (la ruta registra su clase y `SQLSTATE`); los de dominio
            # no arrastran el mensaje de PostgreSQL (H8).
            raise translated from (exc if isinstance(translated, DatabaseUnavailableError) else None)
        except OSError as exc:
            raise DatabaseUnavailableError("No se pudo deshacer: la base de datos no respondio.") from exc
        return UndoResult(merge_id=merge_id, undone_at=undone_at)

    async def _blocking_merge_id(self, merge_id: UUID) -> UUID | None:
        """El merge posterior que bloquea, leido aparte porque la transaccion del undo ya no existe. Si cambio
        entre medias, `None`: el motivo sigue siendo `later_merge`."""
        try:
            async with self._engine.connect() as connection:
                return (await connection.execute(_BLOCKING_MERGE_SQL, {"merge_id": merge_id})).scalar_one_or_none()
        except (SQLAlchemyError, OSError):
            return None
