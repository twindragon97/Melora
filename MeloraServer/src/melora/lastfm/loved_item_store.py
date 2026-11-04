"""SQL de `lastfm_loved_item`: siembra desde la instantánea de loved (M22b S3a, spec m22b-loved-sync DM-2/DM-6/DM-8).

La instantánea son las filas `personalization_signal` con `kind = 'loved'`. El rol `api` solo puede leer de ahí
las columnas de `_SNAPSHOT_COLUMNS` (nunca `SELECT *`) y no puede escribirla. Toda consulta por usuario filtra por `user_id`. `next_batch`, `has_reservable` y
`users_to_sync` son las consultas del planificador, entre usuarios: solo llevan o devuelven `user_id`.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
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
    "AND full_read.signal = 'loved_full' AND full_read.last_success_at > item.updated_at "
    "AND full_read.last_outcome IN (:ok_outcome, :empty_outcome))"
)
# `signal_store` fija `last_success_at` también en un barrido `malformed`; solo `ok` y `empty` son lectura completa buena.
_FULL_READ_OK_OUTCOME = "ok"
_FULL_READ_EMPTY_OUTCOME = "empty"
# Quien vació todos sus loved no tiene filas de señal (M23a las borra), pero sí fila de sync hasta la purga: sin
# la unión, el runner no limpiaría sus ítems y el resolvedor daría like a algo que acaba de desmarcar (hallazgo R10).
_USERS_TO_SYNC = text(
    "SELECT user_id FROM personalization_signal WHERE kind = 'loved' UNION SELECT user_id FROM lastfm_loved_sync"
)

# Elegible: pendiente y sin espera vigente. Lo comparten la selección y `has_reservable` para no divergir.
_ELIGIBLE = "item.resolution_state = 'pending_resolution' AND (item.not_before IS NULL OR item.not_before <= now())"
# DM-8 paso 6 (selección). Es la única consulta entre usuarios por diseño (es el planificador): cada fila lleva
# su `user_id` para que las escrituras posteriores filtren por él. No bloquea filas: el runner tiene el advisory lock.
# Primero todas las incrementales, luego las bulk; dentro de una clase, una por usuario y ronda (ROW_NUMBER), y en
# cada ronda va antes quien lleva más tiempo sin resolver (`last_resolution_at` NULLS FIRST).
_NEXT_BATCH = text(
    "SELECT ranked.user_id, ranked.artist_key, ranked.title_key, ranked.artist_name, ranked.title, "
    "ranked.loved_at, ranked.normalizer_version, ranked.resolution_class "
    "FROM (SELECT item.user_id, item.artist_key, item.title_key, item.artist_name, item.title, item.loved_at, "
    "item.normalizer_version, item.resolution_class, "
    "ROW_NUMBER() OVER (PARTITION BY item.user_id, item.resolution_class "
    "ORDER BY item.first_seen_at, item.artist_key, item.title_key) AS round_number "
    f"FROM lastfm_loved_item item WHERE {_ELIGIBLE}) ranked "
    "LEFT JOIN lastfm_loved_sync sync ON sync.user_id = ranked.user_id "
    "ORDER BY CASE WHEN ranked.resolution_class = :incremental_class THEN 0 ELSE 1 END, ranked.round_number, "
    "sync.last_resolution_at NULLS FIRST, ranked.user_id, ranked.artist_key, ranked.title_key "
    "LIMIT :limit"
)
_HAS_RESERVABLE = text(
    f"SELECT EXISTS (SELECT 1 FROM lastfm_loved_item item WHERE item.resolution_class = :resolution_class "
    f"AND {_ELIGIBLE})"
)


@dataclass(frozen=True)
class LovedItem:
    user_id: UUID
    artist_key: str
    title_key: str
    artist_name: str
    title: str
    loved_at: datetime | None
    normalizer_version: int
    resolution_class: ResolutionClass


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
            result = await connection.execute(
                _RETRY_FAILED_AFTER_FULL_READ,
                {
                    "user_id": user_id,
                    "ok_outcome": _FULL_READ_OK_OUTCOME,
                    "empty_outcome": _FULL_READ_EMPTY_OUTCOME,
                },
            )
            return result.rowcount

    async def users_to_sync(self) -> list[UUID]:
        """Usuarios con instantánea de loved o con fila de sync (incluye a quien ya desmarcó todo)."""
        async with self._engine.connect() as connection:
            rows = (await connection.execute(_USERS_TO_SYNC)).all()
        return [row[0] for row in rows]

    async def next_batch(self, limit: int) -> list[LovedItem]:
        """Hasta `limit` ítems elegibles: incrementales antes que bulk, y un ítem por usuario y ronda."""
        async with self._engine.connect() as connection:
            rows = (
                await connection.execute(
                    _NEXT_BATCH, {"limit": limit, "incremental_class": ResolutionClass.LOVED_INCREMENTAL.value}
                )
            ).all()
        return [
            LovedItem(
                user_id=row[0],
                artist_key=row[1],
                title_key=row[2],
                artist_name=row[3],
                title=row[4],
                loved_at=row[5],
                normalizer_version=row[6],
                resolution_class=ResolutionClass(row[7]),
            )
            for row in rows
        ]

    async def has_reservable(self, klass: ResolutionClass) -> bool:
        """Si hay algún ítem elegible de esa clase (solo entonces el runner renueva la demanda)."""
        async with self._engine.connect() as connection:
            result = await connection.execute(_HAS_RESERVABLE, {"resolution_class": klass.value})
            return bool(result.scalar())
