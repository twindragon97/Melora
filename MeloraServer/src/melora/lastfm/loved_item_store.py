"""SQL de `lastfm_loved_item`: siembra desde la instantánea de loved (M22b S3a, spec m22b-loved-sync DM-2/DM-6/DM-8).

La instantánea son las filas `personalization_signal` con `kind = 'loved'`. El rol `api` solo puede leer de ahí
las columnas de `_SNAPSHOT_COLUMNS` (nunca `SELECT *`) y no puede escribirla. Toda consulta filtra por `user_id`.
"""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from melora.matching.models import ResolutionState
from melora.personalization.ytm_budget_store import ResolutionClass

_ENSURE_SYNC_ROW = text("INSERT INTO lastfm_loved_sync (user_id) VALUES (:user_id) ON CONFLICT DO NOTHING")

# Mientras el usuario no haya completado la carga inicial, todo lo que siembra es `loved_bulk`; después,
# lo nuevo es `loved_incremental` (DM-6). La clase se calcula de la fila de sync, en la misma transacción.
_SEED_ITEMS = text(
    "INSERT INTO lastfm_loved_item (user_id, artist_key, title_key, artist_name, title, loved_at, "
    "normalizer_version, resolution_class, resolution_state) "
    "SELECT signal.user_id, signal.artist_key, signal.title_key, signal.artist_name, signal.title, "
    "signal.event_at, signal.normalizer_version, "
    "CASE WHEN EXISTS (SELECT 1 FROM lastfm_loved_sync sync WHERE sync.user_id = :user_id "
    "AND sync.initial_completed_at IS NULL) THEN :bulk_class ELSE :incremental_class END, "
    "'pending_resolution' "
    "FROM personalization_signal signal WHERE signal.user_id = :user_id AND signal.kind = 'loved' "
    "ON CONFLICT (user_id, artist_key, title_key) DO NOTHING"
)
# DM-8 paso 4: borra lo que ya no está en la instantánea y nunca aplicó un like. `resolved` no se toca jamás.
# `match_resolution` no tiene `user_id`: se une por el `resolution_id` del propio ítem, que ya es del usuario.
# Un caso borrado (`resolution_id IS NULL`, por ON DELETE SET NULL) cuenta como cerrado (hallazgo R3).
_REMOVE_UNLOVED_WITHOUT_LIKE = text(
    "DELETE FROM lastfm_loved_item item WHERE item.user_id = :user_id "
    "AND NOT EXISTS (SELECT 1 FROM personalization_signal signal WHERE signal.user_id = :user_id "
    "AND signal.kind = 'loved' AND signal.artist_key = item.artist_key AND signal.title_key = item.title_key) "
    "AND (item.resolution_state IN ('pending_resolution', 'no_match', 'failed') "
    "OR (item.resolution_state = 'needs_pick' AND (item.resolution_id IS NULL "
    "OR EXISTS (SELECT 1 FROM match_resolution resolution WHERE resolution.id = item.resolution_id "
    "AND resolution.state IN (:dismissed_state, :expired_state)))))"
)
# DM-8 paso 5: tras una lectura completa posterior a su último cambio, un `failed` vuelve a intentarse.
_RETRY_FAILED_AFTER_FULL_READ = text(
    "UPDATE lastfm_loved_item item SET resolution_state = 'pending_resolution', transient_failures = 0, "
    "not_before = NULL, updated_at = now() "
    "WHERE item.user_id = :user_id AND item.resolution_state = 'failed' "
    "AND EXISTS (SELECT 1 FROM lastfm_signal_sync full_read WHERE full_read.user_id = :user_id "
    "AND full_read.signal = 'loved_full' AND full_read.last_success_at > item.updated_at)"
)
_USERS_WITH_SNAPSHOT = text("SELECT DISTINCT user_id FROM personalization_signal WHERE kind = 'loved'")


class LovedItemStore:
    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine

    async def seed_user(self, user_id: UUID) -> int:
        """Crea las filas que falten para las loved del usuario; devuelve cuántas insertó."""
        async with self._engine.begin() as connection:
            await connection.execute(_ENSURE_SYNC_ROW, {"user_id": user_id})
            result = await connection.execute(
                _SEED_ITEMS,
                {
                    "user_id": user_id,
                    "bulk_class": ResolutionClass.LOVED_BULK.value,
                    "incremental_class": ResolutionClass.LOVED_INCREMENTAL.value,
                },
            )
            return result.rowcount

    async def remove_unloved_without_like(self, user_id: UUID) -> int:
        """Borra los ítems que dejaron de estar en loved sin haber aplicado like; devuelve cuántos."""
        async with self._engine.begin() as connection:
            result = await connection.execute(
                _REMOVE_UNLOVED_WITHOUT_LIKE,
                {
                    "user_id": user_id,
                    "dismissed_state": ResolutionState.DISMISSED.value,
                    "expired_state": ResolutionState.EXPIRED.value,
                },
            )
            return result.rowcount

    async def retry_failed_after_full_read(self, user_id: UUID) -> int:
        """Devuelve a `pending_resolution` los `failed` anteriores a la última lectura completa."""
        async with self._engine.begin() as connection:
            result = await connection.execute(_RETRY_FAILED_AFTER_FULL_READ, {"user_id": user_id})
            return result.rowcount

    async def users_with_loved_snapshot(self) -> list[UUID]:
        async with self._engine.connect() as connection:
            rows = (await connection.execute(_USERS_WITH_SNAPSHOT)).all()
        return [row[0] for row in rows]
