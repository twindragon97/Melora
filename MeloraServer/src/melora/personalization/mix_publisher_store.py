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
    ARTIST_SEED_MAX_TRACKS,
    DAILY_MAX_TRACKS_PER_ARTIST,
    DEEP_CUTS_MAX_TRACKS_PER_ARTIST,
    DISCOVERY_MAX_TRACKS_PER_ARTIST,
    GENRE_MAX_TRACKS_PER_ARTIST,
    RADIO_SEED_MAX_TRACKS,
)
from melora.personalization.batch_plan import DAILY, DEEP_CUTS, DISCOVERY, MixRef, seed_of
from melora.personalization.mix_models import MixKind, MixOrigin, MixPresentation
from melora.personalization.turn_queue import MIX_MIN_ITEMS, MIX_TARGET_ITEMS, min_items, target_items

# [SUPOSICIÓN] ADR-0014 §8: cada cuánto se regenera cada tipo.
DAILY_REGENERATION_INTERVAL = timedelta(hours=24)
DISCOVERY_REGENERATION_INTERVAL = timedelta(days=7)
DEEP_CUTS_REGENERATION_INTERVAL = timedelta(days=14)
ARTIST_REGENERATION_INTERVAL = timedelta(days=7)  # m23c §3
GENRE_REGENERATION_INTERVAL = timedelta(days=7)
RADIO_REGENERATION_INTERVAL = timedelta(hours=24)
_REGENERATION_INTERVALS = {
    DAILY: DAILY_REGENERATION_INTERVAL,
    DISCOVERY: DISCOVERY_REGENERATION_INTERVAL,
    DEEP_CUTS: DEEP_CUTS_REGENERATION_INTERVAL,
    MixKind.ARTIST.value: ARTIST_REGENERATION_INTERVAL,
    MixKind.GENRE.value: GENRE_REGENERATION_INTERVAL,
    MixKind.RADIO.value: RADIO_REGENERATION_INTERVAL,
}

# Genre (§4.3): 2 por artista. Radio (§4.4): 10 la semilla (el 20 % de 50, el de la radio `on_demand`); el de 2 por
# similar y el 20 % de la sugerida (25) los aplica el selector, igual que en Artist.
# Artist (§4.2): 10 la semilla y 2 cada similar. Aquí cabe un solo tope, así que es el de la semilla; el de 2 por
# similar lo aplica el selector (`artist_mix.py`), que replanifica la lista entera en cada turno.
_MAX_TRACKS_PER_ARTIST = {
    DAILY: DAILY_MAX_TRACKS_PER_ARTIST,
    DISCOVERY: DISCOVERY_MAX_TRACKS_PER_ARTIST,
    DEEP_CUTS: DEEP_CUTS_MAX_TRACKS_PER_ARTIST,
    MixKind.ARTIST.value: ARTIST_SEED_MAX_TRACKS,
    MixKind.GENRE.value: GENRE_MAX_TRACKS_PER_ARTIST,
    MixKind.RADIO.value: RADIO_SEED_MAX_TRACKS,
}

#: Se conservan la generación vigente y las dos anteriores; las más antiguas se borran.
GENERATIONS_KEPT_BEHIND = 2
FIRST_GENERATION = 1

_LOCK_LINK = text(
    "SELECT 1 FROM lastfm_link WHERE user_id = :user_id AND status = 'linked' "
    "AND lastfm_username_key = :username_key FOR SHARE"
)
# Dos identidades (0051): los tres antiguos por `(kind, slot)` y los de semilla por `(kind, origin, seed_key)`.
# Con mixes sembrados (slot = 0) el filtro por `slot` solo devolvería varias filas, y bloquearía las que no toca.
_LOCK_MIX_UNSEEDED = text(
    "SELECT id, current_generation FROM mix "
    "WHERE user_id = :user_id AND kind = :kind AND slot = :slot AND seed_key IS NULL FOR UPDATE"
)
_LOCK_MIX_SEEDED = text(
    "SELECT id, current_generation FROM mix "
    "WHERE user_id = :user_id AND kind = :kind AND origin = :origin AND seed_key = :seed_key FOR UPDATE"
)
_INSERT_MIX_VALUES = (
    "INSERT INTO mix (id, user_id, kind, slot, current_generation, generated_at, is_filling, next_due_at, "
    "title, display_order, seed_kind, seed_key, seed_name, origin) "
    "VALUES (:id, :user_id, :kind, :slot, :generation, now(), :is_filling, "
    "now() + make_interval(secs => CAST(:due_seconds AS double precision)), "
    ":title, :display_order, :seed_kind, :seed_key, :seed_name, :origin) "
)
# `FOR UPDATE` no bloquea una fila que aún no existe: dos primeras publicaciones a la vez llegan aquí las dos.
# La segunda espera a la primera y no inserta nada (S10i).
# El predicado de cada `ON CONFLICT` es el de su único parcial (0051): sin él Postgres no infiere el índice.
_INSERT_MIX_UNSEEDED = text(
    _INSERT_MIX_VALUES + "ON CONFLICT (user_id, kind, slot) WHERE seed_key IS NULL DO NOTHING RETURNING id"
)
_INSERT_MIX_SEEDED = text(
    _INSERT_MIX_VALUES
    + "ON CONFLICT (user_id, kind, origin, seed_key) WHERE seed_key IS NOT NULL DO NOTHING RETURNING id"
)
_COUNT_ITEMS = text("SELECT count(*) FROM mix_item WHERE mix_id = :mix_id AND generation = :generation")
# Devuelve la identidad **vigente** de lo publicado (M24d S4c-1): `mix_item` no se reescribe al fusionar, así que
# puede llevar A cuando B es la superviviente. Un solo salto a propósito: 0071 comprime las cadenas
# (`test_chain_is_compressed_to_one_hop`); con cadenas largas (p. ej. `TrackAlias`, ADR-0001, no implementada)
# habría que seguirlas. No se usa `resolve_live_track_ids`: `melora.personalization` no importa `acquisition`.
_EXISTING_TRACKS = text(
    "SELECT COALESCE(t.merged_into_id, t.id) FROM mix_item mi JOIN track t ON t.id = mi.track_id "
    "WHERE mi.mix_id = :mix_id AND mi.generation = :generation"
)
# Lo mismo para las candidatas: se planifican en otra transacción, y una fusión entre planificar y publicar las deja
# viejas. Una sentencia en lote; un id inexistente no sale (no se puede insertar de todos modos: FK).
_LIVE_OF_CANDIDATES = text(
    "SELECT t.id, COALESCE(t.merged_into_id, t.id) AS live_id FROM track t WHERE t.id = ANY(CAST(:track_ids AS uuid[]))"
)
_INSERT_ITEMS = text(
    "INSERT INTO mix_item (mix_id, generation, position, track_id) "
    "SELECT :mix_id, :generation, CAST(:offset AS integer) + u.n - 1, u.track_id "
    "FROM unnest(CAST(:track_ids AS uuid[])) WITH ORDINALITY AS u(track_id, n)"
)
_TRACK_ARTISTS = text("SELECT id, primary_artist_id FROM track WHERE id = ANY(CAST(:track_ids AS uuid[]))")
_SET_FILLING = text("UPDATE mix SET is_filling = :is_filling WHERE id = :mix_id")
_SWITCH_GENERATION = text(
    "UPDATE mix SET current_generation = :generation, generated_at = now(), is_filling = :is_filling, "
    "next_due_at = now() + make_interval(secs => CAST(:due_seconds AS double precision)), "
    "title = :title, display_order = :display_order, seed_name = COALESCE(:seed_name, seed_name) "
    "WHERE id = :mix_id"
)
_DELETE_OLD_GENERATIONS = text("DELETE FROM mix_item WHERE mix_id = :mix_id AND generation < :oldest_kept")
_DEFER_OVERDUE = text(
    "UPDATE mix SET next_due_at = now() + make_interval(secs => CAST(:delay_seconds AS double precision)) "
    "WHERE user_id = :user_id AND origin = 'system' AND next_due_at <= now()"
)
# Una radio `on_demand` sin ninguna pista en la generación vigente: el worker no encontró material (m23c §4.5).
_CLOSE_UNBUILT_RADIO = text(
    "UPDATE mix SET is_filling = false WHERE user_id = :user_id AND id = :mix_id AND origin = 'on_demand' "
    "AND is_filling AND NOT EXISTS (SELECT 1 FROM mix_item WHERE mix_id = mix.id AND generation = mix.current_generation)"
)
# Una radio `on_demand` con alguna pista que el worker dio por hecha sin llegar al objetivo (R-sG1, R-sG2): sin
# cerrarla, `claim_next` la reclama cada 5 minutos por «radio a medias». Sin ninguna pista es `_CLOSE_UNBUILT_RADIO`.
_CLOSE_DONE_RADIO = text(
    "UPDATE mix SET is_filling = false WHERE user_id = :user_id AND id = :mix_id AND origin = 'on_demand' "
    "AND is_filling AND EXISTS (SELECT 1 FROM mix_item WHERE mix_id = mix.id AND generation = mix.current_generation)"
)
_DELETE_IDLE_RADIOS = text(
    "DELETE FROM mix WHERE user_id = :user_id AND origin = 'on_demand' "
    "AND last_requested_at < now() - make_interval(secs => CAST(:ttl_seconds AS double precision)) RETURNING id"
)
_DELETE_SURPLUS_DAILY = text(
    "DELETE FROM mix WHERE user_id = :user_id AND kind = 'daily' AND NOT (slot = ANY(CAST(:keep AS integer[]))) "
    "RETURNING id"
)
# Sólo `system`: la radio `on_demand` caduca por su propio plazo de inactividad (m23c §4.5), no por salir de las semillas.
# Vencido y fuera de `keep`: un mix no desaparece por una escucha suelta sino al llegar su `next_due_at` (§4.1).
_DELETE_DEPARTED_SEEDED = text(
    "DELETE FROM mix WHERE user_id = :user_id AND seed_key IS NOT NULL AND origin = 'system' "
    "AND next_due_at <= now() AND NOT EXISTS ("
    "SELECT 1 FROM unnest(CAST(:kinds AS text[]), CAST(:seed_keys AS text[])) AS keep(kind, seed_key) "
    "WHERE keep.kind = mix.kind AND keep.seed_key = mix.seed_key) RETURNING id"
)

MAX_TITLE_LENGTH = 200  # `ck_mix_title_length` (0051)
_CLASSIC_TITLES = {
    MixKind.DISCOVERY.value: "Discovery Mix",
    MixKind.DEEP_CUTS.value: "Deep Cuts",
}


def default_title(kind: str, slot: int) -> str:
    """El título de los tres antiguos: los mismos textos que `mixCardTitle` del cliente (app_strings.dart)."""
    if kind == MixKind.DAILY.value:
        return f"Daily Mix {slot}"
    return _CLASSIC_TITLES[kind]


def _resolve_presentation(ref: MixRef, presentation: MixPresentation | None) -> MixPresentation:
    """La presentación completa del mix: los antiguos reciben su título por defecto; los de semilla lo exigen."""
    if seed_of(ref) is None:
        title = presentation.title if presentation and presentation.title else default_title(ref[0], ref[1])
        order = presentation.display_order if presentation else 0
        return MixPresentation(title[:MAX_TITLE_LENGTH], order)
    if presentation is None or not (presentation.title and presentation.seed_kind and presentation.seed_name):
        raise ValueError("un mix con semilla necesita title, seed_kind y seed_name")
    return MixPresentation(
        presentation.title[:MAX_TITLE_LENGTH], presentation.display_order, presentation.seed_kind,
        presentation.seed_name,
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
        self,
        guard: LinkGuard,
        ref: MixRef,
        track_ids: Sequence[uuid.UUID],
        *,
        jitter_fraction: float,
        presentation: MixPresentation | None = None,
    ) -> PublishResult:
        """Primera publicación: crea el mix y la generación 1 si hay `MIX_MIN_ITEMS` o más pistas.

        Un mix con semilla se crea con su identidad, título y semilla; el `on_demand` lo crea la ruta que lo pide
        (necesita `entry_kind` y `last_requested_at`), no el publicador.
        """
        shown = _resolve_presentation(ref, presentation)
        seed = seed_of(ref)
        if seed is not None and seed[0] == MixOrigin.ON_DEMAND.value:
            raise ValueError("el publicador no crea mixes on_demand")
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
                _INSERT_MIX_UNSEEDED if seed is None else _INSERT_MIX_SEEDED,
                {
                    "id": uuid.uuid4(),
                    "user_id": guard.user_id,
                    "kind": ref[0],
                    "slot": ref[1],
                    "generation": FIRST_GENERATION,
                    "is_filling": len(tracks) < MIX_TARGET_ITEMS,
                    "due_seconds": _due_seconds(ref[0], jitter_fraction),
                    "title": shown.title,
                    "display_order": shown.display_order,
                    "seed_kind": shown.seed_kind,
                    "seed_key": None if seed is None else seed[1],
                    "seed_name": shown.seed_name,
                    "origin": MixOrigin.SYSTEM.value if seed is None else seed[0],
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
            published = list(
                (await connection.execute(_EXISTING_TRACKS, {"mix_id": mix_id, "generation": generation}))
                .scalars()
                .all()
            )
            present = set(published)
            # Las posiciones y el objetivo cuentan filas, no identidades: A y B publicadas a la vez (de antes de
            # este arreglo) son dos filas aunque sean una pista vigente.
            row_count = len(published)
            # Se compara por identidad vigente en los dos lados: con ids crudos A y B entraban las dos.
            requested = _distinct_in_order(track_ids)
            live_of = {
                row.id: row.live_id
                for row in await connection.execute(_LIVE_OF_CANDIDATES, {"track_ids": requested})
            }
            candidates = [
                track for track in _distinct_in_order(live_of.get(track, track) for track in requested)
                if track not in present
            ]
            artist_of = await self._artists_of(connection, [*present, *candidates])
            # Cada turno replanifica y reenvía la lista entera: sin contar lo ya publicado, las pistas de un
            # artista que entran en turnos distintos se suman por encima de su tope.
            fresh = apply_artist_cap(candidates, present, artist_of, _MAX_TRACKS_PER_ARTIST[ref[0]])
            target = target_items(ref)
            fresh = fresh[: max(target - row_count, 0)]
            if not fresh:
                return PublishResult(False, mix_id, row_count)
            await self._insert_items(connection, mix_id, generation, row_count, fresh)
            total = row_count + len(fresh)
            await connection.execute(_SET_FILLING, {"mix_id": mix_id, "is_filling": total < target})
            await self._announce(connection, guard)
            return PublishResult(True, mix_id, total)

    async def publish_regeneration(
        self,
        guard: LinkGuard,
        ref: MixRef,
        track_ids: Sequence[uuid.UUID],
        *,
        jitter_fraction: float,
        presentation: MixPresentation | None = None,
    ) -> PublishResult:
        """Escribe la generación siguiente aparte y la hace vigente de golpe; con menos de 12 conserva la actual.

        Reescribe también `title` y `display_order` (y `seed_name`, que puede haber cambiado de grafía).
        """
        shown = _resolve_presentation(ref, presentation)
        target = target_items(ref)
        tracks = _distinct_in_order(track_ids)[:target]
        async with self._engine.begin() as connection:
            if not await self._link_holds(connection, guard):
                return _LINK_LOST
            existing = await self._lock_mix(connection, guard, ref)
            if existing is None:
                return _NOT_PUBLISHED
            mix_id, generation = existing
            if len(tracks) < min_items(ref):
                return PublishResult(False, mix_id, await self._count(connection, mix_id, generation))
            new_generation = generation + 1
            await self._insert_items(connection, mix_id, new_generation, 0, tracks)
            await connection.execute(
                _SWITCH_GENERATION,
                {
                    "mix_id": mix_id,
                    "generation": new_generation,
                    "is_filling": len(tracks) < target,
                    "due_seconds": _due_seconds(ref[0], jitter_fraction),
                    "title": shown.title,
                    "display_order": shown.display_order,
                    "seed_name": shown.seed_name,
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

    async def remove_departed_seeded(
        self, guard: LinkGuard, keep: Iterable[tuple[str, str]]
    ) -> tuple[uuid.UUID, ...]:
        """Borra los mixes `system` con semilla que ya vencieron y cuya semilla salió. `keep`: `(kind, seed_key)`.

        Los que siguen en `keep` o no han vencido se quedan, y la radio `on_demand` nunca se toca aquí.
        """
        pairs = sorted(set(keep))
        async with self._engine.begin() as connection:
            if not await self._link_holds(connection, guard):
                return ()
            rows = await connection.execute(
                _DELETE_DEPARTED_SEEDED,
                {
                    "user_id": guard.user_id,
                    "kinds": [kind for kind, _ in pairs],
                    "seed_keys": [seed_key for _, seed_key in pairs],
                },
            )
            removed = tuple(rows.scalars().all())
            if removed:
                await self._announce(connection, guard)
            return removed

    async def close_unbuilt_radio(self, guard: LinkGuard, ref: MixRef) -> bool:
        """Deja la radio `on_demand` sin pistas con `is_filling = false` («Not enough music») y avisa al cliente."""
        seed = seed_of(ref)
        if seed is None or seed[0] != MixOrigin.ON_DEMAND.value:
            raise ValueError("sólo se cierra una radio on_demand")
        async with self._engine.begin() as connection:
            if not await self._link_holds(connection, guard):
                return False
            existing = await self._lock_mix(connection, guard, ref)
            if existing is None:
                return False
            result = await connection.execute(
                _CLOSE_UNBUILT_RADIO, {"user_id": guard.user_id, "mix_id": existing[0]}
            )
            if result.rowcount == 0:
                return False
            await self._announce(connection, guard)
            return True

    async def close_done_radio(self, guard: LinkGuard, ref: MixRef) -> bool:
        """Deja la radio `on_demand` con alguna pista, hecha pero por debajo del objetivo, con `is_filling = false` y avisa."""
        seed = seed_of(ref)
        if seed is None or seed[0] != MixOrigin.ON_DEMAND.value:
            raise ValueError("sólo se cierra una radio on_demand")
        async with self._engine.begin() as connection:
            if not await self._link_holds(connection, guard):
                return False
            existing = await self._lock_mix(connection, guard, ref)
            if existing is None:
                return False
            result = await connection.execute(_CLOSE_DONE_RADIO, {"user_id": guard.user_id, "mix_id": existing[0]})
            if result.rowcount == 0:
                return False
            await self._announce(connection, guard)
            return True

    async def remove_idle_radios(self, guard: LinkGuard, idle_ttl: timedelta) -> tuple[uuid.UUID, ...]:
        """Borra las radios `on_demand` sin pedirse desde hace `idle_ttl` (m23c §4.5)."""
        async with self._engine.begin() as connection:
            if not await self._link_holds(connection, guard):
                return ()
            rows = await connection.execute(
                _DELETE_IDLE_RADIOS, {"user_id": guard.user_id, "ttl_seconds": idle_ttl.total_seconds()}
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
        seed = seed_of(ref)
        if seed is None:
            statement = _LOCK_MIX_UNSEEDED
            params = {"user_id": guard.user_id, "kind": ref[0], "slot": ref[1]}
        else:
            statement = _LOCK_MIX_SEEDED
            params = {"user_id": guard.user_id, "kind": ref[0], "origin": seed[0], "seed_key": seed[1]}
        row = (await connection.execute(statement, params)).first()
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
