"""SQL del publicador de mixes (M23b S10, spec m23b §5, DM-43, DM-44, DM-45).

Escribe en `mix` y `mix_item`, y tras cada escritura publica el estado y avisa a los clientes (S11b). Toda publicación abre su transacción
tomando `lastfm_link FOR SHARE` con la `username_key` con la que empezó el turno (el mismo patrón que
`signal_store`): si el vínculo cambió o ya no está `linked`, se descarta todo y se devuelve «no publicado».
Las pistas llegan ya seleccionadas y con el tope por artista aplicado; aquí sólo se comprueban el mínimo y el
máximo. Sin registros: nada de aquí debe salir a un log.
"""

from __future__ import annotations

import uuid
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import timedelta

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from melora.lastfm.personalization_notify import SCOPE_MIXES, notify_mixes_invalidated
from melora.lastfm.readiness_publish import publish_state
from melora.lastfm.signal_store import LinkGuard
from melora.personalization.assembly import (
    DAILY_MAX_TRACKS_PER_ARTIST,
    DEEP_CUTS_MAX_TRACKS_PER_ARTIST,
    DISCOVERY_MAX_TRACKS_PER_ARTIST,
)
from melora.personalization.batch_plan import DAILY, DEEP_CUTS, DISCOVERY, MixRef
from melora.personalization.turn_queue import MIX_MIN_ITEMS, MIX_TARGET_ITEMS

# [SUPOSICIÓN] ADR-0014 §8: cada cuánto se regenera cada tipo.
DAILY_REGENERATION_INTERVAL = timedelta(hours=24)
DISCOVERY_REGENERATION_INTERVAL = timedelta(days=7)
DEEP_CUTS_REGENERATION_INTERVAL = timedelta(days=14)
_REGENERATION_INTERVALS = {
    DAILY: DAILY_REGENERATION_INTERVAL,
    DISCOVERY: DISCOVERY_REGENERATION_INTERVAL,
    DEEP_CUTS: DEEP_CUTS_REGENERATION_INTERVAL,
}

_MAX_TRACKS_PER_ARTIST = {
    DAILY: DAILY_MAX_TRACKS_PER_ARTIST,
    DISCOVERY: DISCOVERY_MAX_TRACKS_PER_ARTIST,
    DEEP_CUTS: DEEP_CUTS_MAX_TRACKS_PER_ARTIST,
}

#: Se conservan la generación vigente y las dos anteriores; las más antiguas se borran.
GENERATIONS_KEPT_BEHIND = 2
FIRST_GENERATION = 1

_LOCK_LINK = text(
    "SELECT 1 FROM lastfm_link WHERE user_id = :user_id AND status = 'linked' "
    "AND lastfm_username_key = :username_key FOR SHARE"
)
_LOCK_MIX = text(
    "SELECT id, current_generation FROM mix WHERE user_id = :user_id AND kind = :kind AND slot = :slot "
    "FOR UPDATE"
)
_INSERT_MIX = text(
    "INSERT INTO mix (id, user_id, kind, slot, current_generation, generated_at, is_filling, next_due_at) "
    "VALUES (:id, :user_id, :kind, :slot, :generation, now(), :is_filling, "
    "now() + make_interval(secs => CAST(:due_seconds AS double precision))) "
    # `FOR UPDATE` no bloquea una fila que aún no existe: dos primeras publicaciones a la vez llegan aquí las dos.
    # La segunda espera a la primera y no inserta nada (S10i).
    # El predicado es el del único parcial de los no sembrados (0051): sin él Postgres no infiere el índice.
    "ON CONFLICT (user_id, kind, slot) WHERE seed_key IS NULL DO NOTHING RETURNING id"
)
_COUNT_ITEMS = text("SELECT count(*) FROM mix_item WHERE mix_id = :mix_id AND generation = :generation")
_EXISTING_TRACKS = text("SELECT track_id FROM mix_item WHERE mix_id = :mix_id AND generation = :generation")
_INSERT_ITEMS = text(
    "INSERT INTO mix_item (mix_id, generation, position, track_id) "
    "SELECT :mix_id, :generation, CAST(:offset AS integer) + u.n - 1, u.track_id "
    "FROM unnest(CAST(:track_ids AS uuid[])) WITH ORDINALITY AS u(track_id, n)"
)
_TRACK_ARTISTS = text("SELECT id, primary_artist_id FROM track WHERE id = ANY(CAST(:track_ids AS uuid[]))")
_SET_FILLING = text("UPDATE mix SET is_filling = :is_filling WHERE id = :mix_id")
_SWITCH_GENERATION = text(
    "UPDATE mix SET current_generation = :generation, generated_at = now(), is_filling = :is_filling, "
    "next_due_at = now() + make_interval(secs => CAST(:due_seconds AS double precision)) WHERE id = :mix_id"
)
_DELETE_OLD_GENERATIONS = text("DELETE FROM mix_item WHERE mix_id = :mix_id AND generation < :oldest_kept")
_DEFER_OVERDUE = text(
    "UPDATE mix SET next_due_at = now() + make_interval(secs => CAST(:delay_seconds AS double precision)) "
    "WHERE user_id = :user_id AND next_due_at <= now()"
)
_DELETE_SURPLUS_DAILY = text(
    "DELETE FROM mix WHERE user_id = :user_id AND kind = 'daily' AND NOT (slot = ANY(CAST(:keep AS integer[]))) "
    "RETURNING id"
)


@dataclass(frozen=True, slots=True)
class PublishResult:
    #: `False`: no se escribió nada (guarda cambiada, pocas pistas o nada que hacer).
    published: bool
    #: El mix afectado o ya existente; `None` si no hay fila.
    mix_id: uuid.UUID | None = None
    #: Pistas de la generación vigente tras la operación.
    item_count: int = 0
    #: `True`: el vínculo de Last.fm ya no casa con el del turno. Es lo único que obliga al turno a abortar;
    #: un mix que ya no existe (`mix_id is None` sin esto) se salta.
    link_lost: bool = False


_NOT_PUBLISHED = PublishResult(False)
_LINK_LOST = PublishResult(False, link_lost=True)


def apply_artist_cap(
    candidates: Sequence[uuid.UUID],
    present: Iterable[uuid.UUID],
    artist_of: Mapping[uuid.UUID, uuid.UUID | None],
    cap: int,
) -> list[uuid.UUID]:
    """Las candidatas, en orden, que no pasan del tope de su artista contando `present` y lo ya aceptado.

    Una pista sin artista no cuenta para ningún tope.
    """
    taken = Counter(artist_of.get(track) for track in present)
    accepted: list[uuid.UUID] = []
    for track in candidates:
        artist = artist_of.get(track)
        if artist is not None and taken[artist] >= cap:
            continue
        accepted.append(track)
        if artist is not None:
            taken[artist] += 1
    return accepted


def _distinct_in_order(track_ids: Iterable[uuid.UUID]) -> list[uuid.UUID]:
    return list(dict.fromkeys(track_ids))


def _due_seconds(kind: str, jitter_fraction: float) -> float:
    return _REGENERATION_INTERVALS[kind].total_seconds() * (1.0 + jitter_fraction)


class PostgresMixPublisherStore:
    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine

    async def publish_initial(
        self, guard: LinkGuard, ref: MixRef, track_ids: Sequence[uuid.UUID], *, jitter_fraction: float
    ) -> PublishResult:
        """Primera publicación: crea el mix y la generación 1 si hay `MIX_MIN_ITEMS` o más pistas."""
        tracks = _distinct_in_order(track_ids)[:MIX_TARGET_ITEMS]
        if len(tracks) < MIX_MIN_ITEMS:
            return _NOT_PUBLISHED
        async with self._engine.begin() as connection:
            if not await self._link_holds(connection, guard):
                return _LINK_LOST
            existing = await self._lock_mix(connection, guard, ref)
            if existing is not None:
                return PublishResult(False, existing[0], await self._count(connection, *existing))
            inserted = await connection.execute(
                _INSERT_MIX,
                {
                    "id": uuid.uuid4(),
                    "user_id": guard.user_id,
                    "kind": ref[0],
                    "slot": ref[1],
                    "generation": FIRST_GENERATION,
                    "is_filling": len(tracks) < MIX_TARGET_ITEMS,
                    "due_seconds": _due_seconds(ref[0], jitter_fraction),
                },
            )
            mix_id = inserted.scalar_one_or_none()
            if mix_id is None:
                existing = await self._lock_mix(connection, guard, ref)
                assert existing is not None  # el conflicto prueba que la fila existe
                return PublishResult(False, existing[0], await self._count(connection, *existing))
            await self._insert_items(connection, mix_id, FIRST_GENERATION, 0, tracks)
            await self._announce(connection, guard)
            return PublishResult(True, mix_id, len(tracks))

    async def append(self, guard: LinkGuard, ref: MixRef, track_ids: Sequence[uuid.UUID]) -> PublishResult:
        """Llenado: añade al final de la vigente lo que falte hasta 25. No toca `generated_at` (DM-45)."""
        async with self._engine.begin() as connection:
            if not await self._link_holds(connection, guard):
                return _LINK_LOST
            existing = await self._lock_mix(connection, guard, ref)
            if existing is None:
                return _NOT_PUBLISHED
            mix_id, generation = existing
            present = set(
                (await connection.execute(_EXISTING_TRACKS, {"mix_id": mix_id, "generation": generation}))
                .scalars()
                .all()
            )
            candidates = [track for track in _distinct_in_order(track_ids) if track not in present]
            artist_of = await self._artists_of(connection, [*present, *candidates])
            # Cada turno replanifica y reenvía la lista entera: sin contar lo ya publicado, las pistas de un
            # artista que entran en turnos distintos se suman por encima de su tope.
            fresh = apply_artist_cap(candidates, present, artist_of, _MAX_TRACKS_PER_ARTIST[ref[0]])
            fresh = fresh[: max(MIX_TARGET_ITEMS - len(present), 0)]
            if not fresh:
                return PublishResult(False, mix_id, len(present))
            await self._insert_items(connection, mix_id, generation, len(present), fresh)
            total = len(present) + len(fresh)
            await connection.execute(
                _SET_FILLING, {"mix_id": mix_id, "is_filling": total < MIX_TARGET_ITEMS}
            )
            await self._announce(connection, guard)
            return PublishResult(True, mix_id, total)

    async def publish_regeneration(
        self, guard: LinkGuard, ref: MixRef, track_ids: Sequence[uuid.UUID], *, jitter_fraction: float
    ) -> PublishResult:
        """Escribe la generación siguiente aparte y la hace vigente de golpe; con menos de 12 conserva la actual."""
        tracks = _distinct_in_order(track_ids)[:MIX_TARGET_ITEMS]
        async with self._engine.begin() as connection:
            if not await self._link_holds(connection, guard):
                return _LINK_LOST
            existing = await self._lock_mix(connection, guard, ref)
            if existing is None:
                return _NOT_PUBLISHED
            mix_id, generation = existing
            if len(tracks) < MIX_MIN_ITEMS:
                return PublishResult(False, mix_id, await self._count(connection, mix_id, generation))
            new_generation = generation + 1
            await self._insert_items(connection, mix_id, new_generation, 0, tracks)
            await connection.execute(
                _SWITCH_GENERATION,
                {
                    "mix_id": mix_id,
                    "generation": new_generation,
                    "is_filling": len(tracks) < MIX_TARGET_ITEMS,
                    "due_seconds": _due_seconds(ref[0], jitter_fraction),
                },
            )
            await connection.execute(
                _DELETE_OLD_GENERATIONS,
                {"mix_id": mix_id, "oldest_kept": new_generation - GENERATIONS_KEPT_BEHIND},
            )
            await self._announce(connection, guard)
            return PublishResult(True, mix_id, len(tracks))

    async def remove_surplus_daily(self, guard: LinkGuard, keep_slots: Iterable[int]) -> tuple[uuid.UUID, ...]:
        """Borra los Daily de otros slots (y con ellos sus items, por cascada). Devuelve sus ids."""
        async with self._engine.begin() as connection:
            if not await self._link_holds(connection, guard):
                return ()
            rows = await connection.execute(
                _DELETE_SURPLUS_DAILY, {"user_id": guard.user_id, "keep": sorted(set(keep_slots))}
            )
            removed = tuple(rows.scalars().all())
            if removed:
                await self._announce(connection, guard)
            return removed

    async def defer_overdue_regenerations(self, guard: LinkGuard, delay: timedelta) -> int:
        """Aplaza `delay` los mixes que siguen vencidos tras agotar una regeneración sin publicarlos.

        Sin esto `promote_due_regenerations` los vuelve a promover enseguida y el presupuesto se gasta sin fin.
        Un mix que sí se regeneró ya tiene un plazo futuro y no se toca. No cambia nada visible: sin aviso.
        """
        async with self._engine.begin() as connection:
            if not await self._link_holds(connection, guard):
                return 0
            result = await connection.execute(
                _DEFER_OVERDUE, {"user_id": guard.user_id, "delay_seconds": delay.total_seconds()}
            )
            return result.rowcount

    @staticmethod
    async def _announce(connection: AsyncConnection, guard: LinkGuard) -> None:
        """Con la escritura ya hecha y en su misma transacción: el estado publicado y el aviso a los clientes.

        Ambos se entregan al confirmar, y si la transacción se deshace no sale ninguno (DM-23, §5).
        """
        await publish_state(connection, guard.user_id)
        await notify_mixes_invalidated(connection, guard.user_id, SCOPE_MIXES)

    @staticmethod
    async def _link_holds(connection: AsyncConnection, guard: LinkGuard) -> bool:
        row = await connection.execute(
            _LOCK_LINK, {"user_id": guard.user_id, "username_key": guard.username_key}
        )
        return row.first() is not None

    @staticmethod
    async def _lock_mix(
        connection: AsyncConnection, guard: LinkGuard, ref: MixRef
    ) -> tuple[uuid.UUID, int] | None:
        row = (
            await connection.execute(_LOCK_MIX, {"user_id": guard.user_id, "kind": ref[0], "slot": ref[1]})
        ).first()
        return None if row is None else (row.id, row.current_generation)

    @staticmethod
    async def _artists_of(
        connection: AsyncConnection, track_ids: list[uuid.UUID]
    ) -> dict[uuid.UUID, uuid.UUID | None]:
        rows = await connection.execute(_TRACK_ARTISTS, {"track_ids": track_ids})
        return {row.id: row.primary_artist_id for row in rows}

    @staticmethod
    async def _count(connection: AsyncConnection, mix_id: uuid.UUID, generation: int) -> int:
        return (await connection.execute(_COUNT_ITEMS, {"mix_id": mix_id, "generation": generation})).scalar_one()

    @staticmethod
    async def _insert_items(
        connection: AsyncConnection,
        mix_id: uuid.UUID,
        generation: int,
        offset: int,
        track_ids: list[uuid.UUID],
    ) -> None:
        await connection.execute(
            _INSERT_ITEMS,
            {"mix_id": mix_id, "generation": generation, "offset": offset, "track_ids": track_ids},
        )
