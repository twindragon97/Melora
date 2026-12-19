"""SQL de las superficies de recomendación. Por ahora, las Quick picks.

Se escribe en `recommendation_set` y `recommendation_item` con la misma guarda de la cuenta que el publicador de
mixes: lee sin cerrojo que la cuenta existe y, si se borra después, falla la clave foránea del `INSERT`. En los dos
casos no se escribe nada.
Sin registros: nada de aquí debe salir a un log.
"""

from __future__ import annotations

import uuid
from collections.abc import Collection, Sequence
from datetime import datetime

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from melora.lastfm.personalization_notify import SCOPE_MIXES, notify_mixes_invalidated
from melora.lastfm.signal_store import LinkGuard
from melora.personalization.account_gone import when_account_gone
from melora.personalization.because import BECAUSE_ALBUMS, CatalogAlbum
from melora.personalization.profile_store import read_artist_signals
from melora.personalization.quick_picks import QUICK_PICKS_MIN, QUICK_PICKS_SIZE

SURFACE_QUICK_PICKS = "quick_picks"
SURFACE_BECAUSE = "because_you_played"

# Lectura sin cerrojo: el worker no puede bloquear `app_user`. La carrera con el borrado de la cuenta la resuelve
# la clave foránea del `INSERT` (ver `account_gone`).
_READ_USER = text("SELECT 1 FROM app_user WHERE id = :user_id")
_DELETE_SET = text("DELETE FROM recommendation_set WHERE user_id = :user_id AND surface = :surface")
_INSERT_SET = text(
    "INSERT INTO recommendation_set (user_id, surface, generated_at) VALUES (:user_id, :surface, now())"
)
_INSERT_ITEMS = text(
    "INSERT INTO recommendation_item (user_id, surface, position, track_id) "
    "SELECT :user_id, :surface, u.n - 1, u.track_id "
    "FROM unnest(CAST(:track_ids AS uuid[])) WITH ORDINALITY AS u(track_id, n)"
)
_PREVIOUS = text(
    "SELECT track_id FROM recommendation_item WHERE user_id = :user_id AND surface = :surface ORDER BY position"
)
_PREVIOUS_SEED = text(
    "SELECT seed_artist_key, seed_changed_at FROM recommendation_set WHERE user_id = :user_id AND surface = :surface"
)
_INSERT_BECAUSE_SET = text(
    "INSERT INTO recommendation_set (user_id, surface, seed_artist_key, seed_artist_name, seed_changed_at, generated_at) "
    "VALUES (:user_id, :surface, :seed_key, :seed_name, COALESCE(CAST(:changed_at AS timestamptz), now()), now())"
)
_INSERT_ALBUM_ITEMS = text(
    "INSERT INTO recommendation_item (user_id, surface, position, album_id) "
    "SELECT :user_id, :surface, u.n - 1, u.album_id "
    "FROM unnest(CAST(:album_ids AS uuid[])) WITH ORDINALITY AS u(album_id, n)"
)
# Un solo salto a propósito: ver la nota sobre `_SELECT_LOCAL_LISTENS` en `readiness_store` (las escuchas de la
# absorbida cuentan bajo el artista de la superviviente; 0071 comprime las cadenas, revisar si hubiera largas).
_LISTENS_SINCE = text(
    "SELECT artist.name_normalized, count(*) FROM listen JOIN track ON track.id = listen.track_id "
    "JOIN track live ON live.id = COALESCE(track.merged_into_id, track.id) "
    "JOIN artist ON artist.id = live.primary_artist_id "
    "WHERE listen.user_id = :user_id AND listen.started_at >= :since GROUP BY artist.name_normalized"
)
# El worker lee de `album` sólo `id`, `primary_artist_id` y `release_type` (0047).
_ALBUMS_OF_ARTISTS = text(
    "SELECT album.id, artist.name_normalized AS artist_key, album.release_type FROM album "
    "JOIN artist ON artist.id = album.primary_artist_id WHERE artist.name_normalized = ANY(CAST(:keys AS text[]))"
)
_WITH_AUDIO = text("SELECT DISTINCT track_id FROM track_asset WHERE track_id = ANY(CAST(:track_ids AS uuid[]))")


class PostgresRecommendationStore:
    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine

    @when_account_gone(False)
    async def save_quick_picks(self, guard: LinkGuard, track_ids: Sequence[uuid.UUID]) -> bool:
        """Reemplaza el conjunto anterior; con menos de `QUICK_PICKS_MIN` lo borra. `False` si la guarda cambió."""
        tracks = list(dict.fromkeys(track_ids))[:QUICK_PICKS_SIZE]
        params = {"user_id": guard.user_id, "surface": SURFACE_QUICK_PICKS}
        async with self._engine.begin() as connection:
            row = await connection.execute(_READ_USER, {"user_id": guard.user_id})
            if row.first() is None:
                return False
            await connection.execute(_DELETE_SET, params)
            if len(tracks) >= QUICK_PICKS_MIN:
                await connection.execute(_INSERT_SET, params)
                await connection.execute(_INSERT_ITEMS, {**params, "track_ids": tracks})
            await notify_mixes_invalidated(connection, guard.user_id, SCOPE_MIXES)
            return True

    async def previous_quick_picks(self, user_id: uuid.UUID) -> tuple[uuid.UUID, ...]:
        async with self._engine.connect() as connection:
            rows = await connection.execute(_PREVIOUS, {"user_id": user_id, "surface": SURFACE_QUICK_PICKS})
            return tuple(rows.scalars().all())

    @when_account_gone(False)
    async def save_because(
        self,
        guard: LinkGuard,
        seed_artist_key: str,
        seed_artist_name: str,
        album_ids: Sequence[uuid.UUID],
    ) -> bool:
        """Reemplaza «Because you played»; con menos de `BECAUSE_ALBUMS` borra el conjunto. `False` si cambió la guarda.

        `seed_changed_at` sólo cambia cuando cambia X: con la misma X conserva el anterior.
        """
        albums = list(dict.fromkeys(album_ids))[:BECAUSE_ALBUMS]
        params = {"user_id": guard.user_id, "surface": SURFACE_BECAUSE}
        async with self._engine.begin() as connection:
            row = await connection.execute(_READ_USER, {"user_id": guard.user_id})
            if row.first() is None:
                return False
            previous = (await connection.execute(_PREVIOUS_SEED, params)).first()
            await connection.execute(_DELETE_SET, params)
            if len(albums) >= BECAUSE_ALBUMS:
                kept_changed_at = previous.seed_changed_at if previous and previous.seed_artist_key == seed_artist_key else None
                await connection.execute(
                    _INSERT_BECAUSE_SET,
                    {**params, "seed_key": seed_artist_key, "seed_name": seed_artist_name, "changed_at": kept_changed_at},
                )
                await connection.execute(_INSERT_ALBUM_ITEMS, {**params, "album_ids": albums})
            await notify_mixes_invalidated(connection, guard.user_id, SCOPE_MIXES)
            return True

    async def previous_because_seed(self, user_id: uuid.UUID) -> str | None:
        async with self._engine.connect() as connection:
            row = await connection.execute(_PREVIOUS_SEED, {"user_id": user_id, "surface": SURFACE_BECAUSE})
            found = row.first()
            return found.seed_artist_key if found else None

    async def artist_plays_30d(self, user_id: uuid.UUID, since: datetime, *, use_listening_history: bool) -> dict[str, int]:
        """Escuchas por artista desde `since`: `recent_artist` de Last.fm y, con el interruptor, `listen` (el mayor).

        Con el interruptor apagado `listen` no se consulta. Local y Last.fm no se suman: el scrobbling reenvía las
        escuchas locales a Last.fm, y sumarlas las contaría dos veces.
        """
        async with self._engine.connect() as connection:
            signals = await read_artist_signals(connection, user_id, use_listening_history=False)
            plays = dict(signals.recent)
            if use_listening_history:
                rows = await connection.execute(_LISTENS_SINCE, {"user_id": user_id, "since": since})
                for artist_key, listens in rows:
                    plays[artist_key] = max(plays.get(artist_key, 0), listens)
            return plays

    async def albums_of_artists(self, artist_keys: Collection[str]) -> tuple[CatalogAlbum, ...]:
        if not artist_keys:
            return ()
        async with self._engine.connect() as connection:
            rows = await connection.execute(_ALBUMS_OF_ARTISTS, {"keys": list(artist_keys)})
            return tuple(CatalogAlbum(row.id, row.artist_key, row.release_type) for row in rows)

    async def tracks_with_audio(self, track_ids: Collection[uuid.UUID]) -> frozenset[uuid.UUID]:
        if not track_ids:
            return frozenset()
        async with self._engine.connect() as connection:
            rows = await connection.execute(_WITH_AUDIO, {"track_ids": list(track_ids)})
            return frozenset(rows.scalars().all())
