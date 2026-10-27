"""Resolución perezosa de carátulas de filas ya existentes (M27 spec §1.12, S-bf2).

Las filas anteriores a S-bf1/S9b tienen `artwork_id NULL` y ningún `ImageRef` guardado.
Cuando una respuesta sirve una de ellas, se encola aquí (en memoria, sin duplicados, con
tope y descartando la más antigua, M5); un bucle del `lifespan` la resuelve a **una
llamada cada 2 s** contra la **API** de YouTube Music. Por eso respeta `RateLimited` y
para 10 min (no es el `ImageHostLimiter`, que es de las descargas de imagen al CDN).

Una entidad sólo sale de la cola cuando se ha tratado, así que un 429 no consume nada.
"""

from __future__ import annotations

import asyncio
import logging
from collections import OrderedDict
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Final
from uuid import UUID

from asyncpg.exceptions import CannotConnectNowError, TooManyConnectionsError
from sqlalchemy import text
from sqlalchemy.exc import (
    DBAPIError,
    InterfaceError,
    OperationalError,
    SQLAlchemyError,
    TimeoutError as PoolTimeoutError,
)
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from melora.catalog.artist_identity import browse_ids_of_artists
from melora.media.artwork_models import ArtworkKind
from melora.media.artwork_store import ArtworkStore, largest_image_source
from melora.media.artwork_virtual import VirtualArtworkKind, attach_virtual_alias
from melora.platform.errors import ConfigurationError, DatabaseUnavailableError
from melora.platform.keyring import Keyring
from melora.providers.catalog import ImageRef, MusicCatalogProvider
from melora.providers.errors import RateLimited

logger = logging.getLogger(__name__)

QUEUE_CAPACITY: Final = 500
CALL_INTERVAL_SECONDS: Final = 2.0
RATE_LIMIT_BRAKE_SECONDS: Final = 600.0
PROVIDER_CALL_TIMEOUT_SECONDS: Final = 30.0
#: Entidades ya tratadas que no vuelven a encolarse (si no, una sin imagen se pediría en
#: cada respuesta que la sirva).
_SETTLED_MEMORY: Final = 2000


class BackfillEntity(StrEnum):
    TRACK = "track"
    ARTIST = "artist"
    FOLLOWED_EXTERNAL_ARTIST = "followed_external_artist"
    SAVED_EXTERNAL_ALBUM = "saved_external_album"


BackfillKey = tuple[BackfillEntity, UUID]

# Nombres de tabla fijos de este módulo, nunca de la entrada.
_FILL_SQL: Final = {
    entity: text(
        f"UPDATE {entity.value} SET artwork_id = :artwork_id "
        "WHERE id = :entity_id AND artwork_id IS NULL"
    )
    for entity in BackfillEntity
}
# La imagen de una canción de YouTube Music es la portada de su álbum, y los álbumes del
# catálogo no tienen id de proveedor con el que pedirla (F10).
# D-255: la portada oficial es la de la grabación de audio (ATV); la de un videoclip es un
# fotograma. `track.is_official_audio` (ya persistido, sin migración) distingue ambas. Una
# pista de vídeo sólo rellena el álbum si éste no tiene ninguna pista ATV con grabación a
# la espera de su carátula; si no, queda `NULL` y la ATV lo rellenará.
_FILL_ALBUMS_OF_TRACK_SQL = text(
    "UPDATE album SET artwork_id = :artwork_id WHERE artwork_id IS NULL "
    "AND id IN (SELECT album_id FROM album_track WHERE track_id = :entity_id) "
    "AND ((SELECT is_official_audio FROM track WHERE id = :entity_id) "
    "OR NOT EXISTS (SELECT 1 FROM album_track other "
    "JOIN track other_track ON other_track.id = other.track_id "
    "WHERE other.album_id = album.id AND other_track.is_official_audio "
    "AND EXISTS (SELECT 1 FROM track_recording r WHERE r.track_id = other_track.id))) "
    "RETURNING id"
)
# Pasada de arranque (D-251): el álbum sin carátula toma la de la primera pista de su
# tracklist que la tenga. Idempotente, sin cola ni proveedor, y nunca pisa una existente.
_FILL_ALBUMS_FROM_TRACKS_SQL = text(
    "UPDATE album SET artwork_id = first_cover.artwork_id "
    "FROM (SELECT DISTINCT ON (at.album_id) at.album_id, t.artwork_id "
    "FROM album_track at JOIN track t ON t.id = at.track_id "
    "WHERE t.artwork_id IS NOT NULL "
    "ORDER BY at.album_id, t.is_official_audio DESC, at.disc_no, at.track_no) AS first_cover "
    "WHERE album.id = first_cover.album_id AND album.artwork_id IS NULL "
    "RETURNING album.id, album.artwork_id"
)
# F26: la pasada de arranque acotada a los álbumes de una pista, para no esperar al próximo
# arranque. Una portada de vídeo sólo entra si el álbum no tiene una ATV con grabación aún
# sin portada (D-255) o si `allow_video` dice que esa ATV ya no la tendrá (el proveedor no
# devolvió imagen). Una ATV con portada ya existente (S-bf1) gana siempre por el orden.
_FILL_ALBUMS_OF_TRACK_FROM_TRACKS_SQL = text(
    "UPDATE album SET artwork_id = first_cover.artwork_id "
    "FROM (SELECT DISTINCT ON (at.album_id) at.album_id, t.artwork_id, t.is_official_audio "
    "FROM album_track at JOIN track t ON t.id = at.track_id "
    "WHERE t.artwork_id IS NOT NULL "
    "ORDER BY at.album_id, t.is_official_audio DESC, at.disc_no, at.track_no) AS first_cover "
    "WHERE album.id = first_cover.album_id AND album.artwork_id IS NULL "
    "AND album.id IN (SELECT album_id FROM album_track WHERE track_id = :entity_id) "
    "AND (first_cover.is_official_audio OR CAST(:allow_video AS boolean) "
    "OR NOT EXISTS (SELECT 1 FROM album_track pending "
    "JOIN track pending_track ON pending_track.id = pending.track_id "
    "WHERE pending.album_id = album.id AND pending_track.is_official_audio "
    "AND pending_track.artwork_id IS NULL "
    "AND EXISTS (SELECT 1 FROM track_recording r WHERE r.track_id = pending_track.id))) "
    "RETURNING album.id, album.artwork_id"
)
_TRACK_VIDEO_SQL = text(
    "SELECT r.video_id FROM track_recording r JOIN track t ON t.id = r.track_id "
    "WHERE t.id = :entity_id AND t.artwork_id IS NULL ORDER BY r.video_id LIMIT 1"
)
_ARTIST_PENDING_SQL = text("SELECT 1 FROM artist WHERE id = :entity_id AND artwork_id IS NULL")
_BROWSE_ID_SQL = {
    BackfillEntity.FOLLOWED_EXTERNAL_ARTIST: text(
        "SELECT browse_id FROM followed_external_artist "
        "WHERE id = :entity_id AND artwork_id IS NULL"
    ),
    BackfillEntity.SAVED_EXTERNAL_ALBUM: text(
        "SELECT browse_id FROM saved_external_album WHERE id = :entity_id AND artwork_id IS NULL"
    ),
}

# Barrido de arranque (D-251, spec §1.2): sólo filas `NULL` que el relleno sabría resolver
# (M1), con cursor por clave. Los nombres de tabla son fijos de este módulo.
SWEEP_PAGE_SIZE: Final = 100
MAX_CONSECUTIVE_DATABASE_FAILURES: Final = 5
_SWEEP_START: Final = UUID(int=0)
_SWEEP_ORDER: Final = (
    BackfillEntity.TRACK,
    BackfillEntity.ARTIST,
    BackfillEntity.FOLLOWED_EXTERNAL_ARTIST,
    BackfillEntity.SAVED_EXTERNAL_ALBUM,
)
_SWEEP_PAGE_TAIL: Final = "AND id > :after ORDER BY id LIMIT :page_size"
_SWEEP_PAGE_SQL = {
    BackfillEntity.TRACK: text(
        "SELECT id FROM track WHERE artwork_id IS NULL "
        "AND EXISTS (SELECT 1 FROM track_recording r WHERE r.track_id = track.id) "
        + _SWEEP_PAGE_TAIL
    ),
    # Misma regla de canal que `_BROWSE_REFS_OF_ARTISTS_SQL`.
    BackfillEntity.ARTIST: text(
        "SELECT id FROM artist WHERE artwork_id IS NULL AND ("
        "EXISTS (SELECT 1 FROM artist_provider_ref p WHERE p.artist_id = artist.id "
        "  AND p.provider = 'youtube_music') "
        "OR EXISTS (SELECT 1 FROM artist_provider_ref mb "
        "  JOIN musicbrainz_lookup lookup "
        "    ON CAST(lookup.mbid AS text) = mb.external_id AND lookup.status = 'resolved' "
        "  WHERE mb.artist_id = artist.id AND mb.provider = 'musicbrainz' "
        "  AND lookup.channel_id IS NOT NULL "
        "  AND NOT EXISTS (SELECT 1 FROM artist_provider_ref own "
        "    WHERE own.provider = 'youtube_music' AND own.external_id = lookup.channel_id))) "
        + _SWEEP_PAGE_TAIL
    ),
    BackfillEntity.FOLLOWED_EXTERNAL_ARTIST: text(
        "SELECT id FROM followed_external_artist "
        "WHERE artwork_id IS NULL AND browse_id IS NOT NULL " + _SWEEP_PAGE_TAIL
    ),
    BackfillEntity.SAVED_EXTERNAL_ALBUM: text(
        "SELECT id FROM saved_external_album "
        "WHERE artwork_id IS NULL AND browse_id IS NOT NULL " + _SWEEP_PAGE_TAIL
    ),
}


class ArtworkBackfillQueue:
    """Cola de dos carriles (D-251, spec §1.3) con dedup por entidad.

    `served` (lo que una respuesta acaba de servir, con tope) va siempre primero; `sweep`
    (la página del barrido de arranque) sólo se atiende cuando `served` está vacío. Cada
    carril tiene su propia memoria de asentadas, para que un barrido grande no expulse las
    del servido. Un solo hilo de eventos: sin cerrojos.
    """

    def __init__(self, capacity: int = QUEUE_CAPACITY) -> None:
        self._capacity = capacity
        self._served: OrderedDict[BackfillKey, None] = OrderedDict()
        self._sweep: OrderedDict[BackfillKey, None] = OrderedDict()
        self._served_settled: OrderedDict[BackfillKey, None] = OrderedDict()
        self._sweep_settled: OrderedDict[BackfillKey, None] = OrderedDict()

    def __len__(self) -> int:
        return len(self._served) + len(self._sweep)

    def _is_settled(self, key: BackfillKey) -> bool:
        return key in self._served_settled or key in self._sweep_settled

    def enqueue(self, entity: BackfillEntity, entity_id: UUID) -> None:
        key = (entity, entity_id)
        if self._is_settled(key) or key in self._served:
            return
        # Una clave del barrido que se sirve pasa al carril servido.
        self._sweep.pop(key, None)
        self._served[key] = None
        while len(self._served) > self._capacity:
            self._served.popitem(last=False)

    def enqueue_many(self, entity: BackfillEntity, entity_ids: Iterable[UUID]) -> None:
        for entity_id in entity_ids:
            self.enqueue(entity, entity_id)

    def enqueue_sweep(self, entity: BackfillEntity, entity_id: UUID) -> bool:
        """Devuelve si la clave entró en el carril (no estaba ya en cola ni asentada)."""
        key = (entity, entity_id)
        if self._is_settled(key) or key in self._served or key in self._sweep:
            return False
        self._sweep[key] = None
        return True

    def peek(self) -> BackfillKey | None:
        return next(iter(self._served), None) or next(iter(self._sweep), None)

    def settle(self, key: BackfillKey) -> None:
        if key in self._served:
            del self._served[key]
            self._remember(self._served_settled, key)
            return
        self._sweep.pop(key, None)
        self._remember(self._sweep_settled, key)

    @staticmethod
    def _remember(memory: OrderedDict[BackfillKey, None], key: BackfillKey) -> None:
        memory[key] = None
        while len(memory) > _SETTLED_MEMORY:
            memory.popitem(last=False)


@dataclass(frozen=True, slots=True)
class _Lookup:
    """Qué pedir al proveedor para una entidad."""

    provider_id: str
    kind: ArtworkKind


# asyncpg lanza estos dos al conectar y llegan sin traducir a SQLAlchemy.
_CONNECT_TIME_ERRORS: Final = (CannotConnectNowError, TooManyConnectionsError)
_CONNECTION_ERRORS: Final = (
    OSError,
    OperationalError,
    InterfaceError,
    PoolTimeoutError,
    *_CONNECT_TIME_ERRORS,
)
_DATABASE_ERRORS: Final = (OSError, SQLAlchemyError, *_CONNECT_TIME_ERRORS)


def _is_connection_error(exc: Exception) -> bool:
    """Sólo la caída de la conexión es "la base no responde"; un fallo de datos es de la fila.

    El agotamiento del pool (`TimeoutError` de SQLAlchemy) también es presión de conexiones,
    no un fallo de la fila.
    """
    if isinstance(exc, _CONNECTION_ERRORS):
        return True
    return isinstance(exc, DBAPIError) and exc.connection_invalidated


class ArtworkBackfillStore:
    def __init__(self, engine: AsyncEngine, keyring_provider: Callable[[], Keyring]) -> None:
        self._engine = engine
        self._keyring_provider = keyring_provider

    async def lookup(self, entity: BackfillEntity, entity_id: UUID) -> _Lookup | None:
        """El id del proveedor de una entidad que **sigue** sin carátula; `None` si no hay."""
        params = {"entity_id": entity_id}
        try:
            async with self._engine.connect() as connection:
                if entity is BackfillEntity.TRACK:
                    video_id = (await connection.execute(_TRACK_VIDEO_SQL, params)).scalar()
                    return _Lookup(video_id, ArtworkKind.COVER) if video_id else None
                if entity is BackfillEntity.ARTIST:
                    pending = (await connection.execute(_ARTIST_PENDING_SQL, params)).first()
                    if pending is None:
                        return None
                    channels = await browse_ids_of_artists(connection, [entity_id])
                    channel = channels.get(entity_id)
                    return _Lookup(channel, ArtworkKind.ARTIST) if channel else None
                browse_id = (await connection.execute(_BROWSE_ID_SQL[entity], params)).scalar()
                if not browse_id:
                    return None
                kind = (
                    ArtworkKind.COVER
                    if entity is BackfillEntity.SAVED_EXTERNAL_ALBUM
                    else ArtworkKind.ARTIST
                )
                return _Lookup(browse_id, kind)
        except _DATABASE_ERRORS as exc:
            if not _is_connection_error(exc):
                raise
            raise DatabaseUnavailableError(
                "No se pudo leer la entidad de la carátula: la base de datos no respondió."
            ) from exc

    def keyring(self) -> Keyring:
        """El llavero de los alias; `ConfigurationError` si no está disponible."""
        return self._keyring_provider()

    async def fill_if_null(
        self,
        entity: BackfillEntity,
        entity_id: UUID,
        artwork_id: UUID,
        keyring: Keyring | None = None,
    ) -> None:
        # Antes de abrir la transacción: un llavero roto no es un fallo de la base y no
        # debe deshacer un relleno ya pagado con la llamada al proveedor.
        keyring = keyring if keyring is not None else self.keyring()
        try:
            async with self._engine.begin() as connection:
                params = {"artwork_id": artwork_id, "entity_id": entity_id}
                filled = await connection.execute(_FILL_SQL[entity], params)
                if filled.rowcount != 1:
                    return
                # El alias va en la misma transaccion que el relleno (spec 2.3): o hay
                # carátula y alias, o ninguno de los dos.
                await attach_virtual_alias(
                    connection, keyring, VirtualArtworkKind(entity.value), entity_id, artwork_id
                )
                if entity is BackfillEntity.TRACK:
                    albums = await connection.execute(_FILL_ALBUMS_OF_TRACK_SQL, params)
                    for album_id in albums.scalars().all():
                        await attach_virtual_alias(
                            connection, keyring, VirtualArtworkKind.ALBUM, album_id, artwork_id
                        )
                    await self._fill_albums_of_track_from_tracks(
                        connection, keyring, entity_id, allow_video=False
                    )
        except _DATABASE_ERRORS as exc:
            if not _is_connection_error(exc):
                raise
            raise DatabaseUnavailableError(
                "No se pudo fijar la carátula: la base de datos no respondió."
            ) from exc

    @staticmethod
    async def _fill_albums_of_track_from_tracks(
        connection: AsyncConnection, keyring: Keyring, track_id: UUID, *, allow_video: bool
    ) -> None:
        filled = await connection.execute(
            _FILL_ALBUMS_OF_TRACK_FROM_TRACKS_SQL,
            {"entity_id": track_id, "allow_video": allow_video},
        )
        for album_id, artwork_id in filled.all():
            await attach_virtual_alias(
                connection, keyring, VirtualArtworkKind.ALBUM, album_id, artwork_id
            )

    async def release_albums_of_track(self, track_id: UUID, keyring: Keyring) -> None:
        """La ATV no tendrá portada: sus álbumes pueden tomar la de un vídeo (F26)."""
        try:
            async with self._engine.begin() as connection:
                await self._fill_albums_of_track_from_tracks(
                    connection, keyring, track_id, allow_video=True
                )
        except _DATABASE_ERRORS as exc:
            if not _is_connection_error(exc):
                raise
            raise DatabaseUnavailableError(
                "No se pudo rellenar los álbumes de la pista: la base de datos no respondió."
            ) from exc

    async def sweep_page(self, entity: BackfillEntity, after: UUID, limit: int) -> list[UUID]:
        """Los ids resolubles sin carátula de `entity` por encima de `after`, ordenados."""
        try:
            async with self._engine.connect() as connection:
                result = await connection.execute(
                    _SWEEP_PAGE_SQL[entity], {"after": after, "page_size": limit}
                )
                return [row.id for row in result]
        except _DATABASE_ERRORS as exc:
            if not _is_connection_error(exc):
                raise
            raise DatabaseUnavailableError(
                "No se pudo leer la página del barrido: la base de datos no respondió."
            ) from exc

    async def fill_albums_from_tracks(self) -> int:
        """Devuelve cuántos álbumes se rellenaron.

        Sin llavero se aborta antes de tocar nada (`ConfigurationError`): rellenar sin alias
        dejaría álbumes con carátula y sin id virtual que avisar.
        """
        keyring = self.keyring()
        try:
            async with self._engine.begin() as connection:
                filled = (await connection.execute(_FILL_ALBUMS_FROM_TRACKS_SQL)).all()
                for album_id, artwork_id in filled:
                    await attach_virtual_alias(
                        connection, keyring, VirtualArtworkKind.ALBUM, album_id, artwork_id
                    )
                return len(filled)
        except _DATABASE_ERRORS as exc:
            if not _is_connection_error(exc):
                raise
            raise DatabaseUnavailableError(
                "No se pudo rellenar las carátulas de los álbumes: la base de datos no respondió."
            ) from exc


class ArtworkBackfill:
    def __init__(
        self,
        queue: ArtworkBackfillQueue,
        store: ArtworkBackfillStore,
        artwork_store: ArtworkStore,
        provider_factory: Callable[[], MusicCatalogProvider],
        *,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._queue = queue
        self._store = store
        self._artwork_store = artwork_store
        self._provider_factory = provider_factory
        self._clock = clock
        self._sleep = sleep
        self._halted_until: datetime | None = None
        self._sweep_kind_index = 0
        self._sweep_after = _SWEEP_START
        self._database_down_warned = False
        self._keyring_warned = False
        self._failing_key: BackfillKey | None = None
        self._failing_count = 0

    async def _load_sweep_page(self) -> None:
        """Carga la siguiente página con filas en el carril `sweep` (cola vacía)."""
        while self._sweep_kind_index < len(_SWEEP_ORDER):
            entity = _SWEEP_ORDER[self._sweep_kind_index]
            try:
                ids = await self._store.sweep_page(entity, self._sweep_after, SWEEP_PAGE_SIZE)
            except Exception as exc:
                # El cursor no avanza: la misma página se reintenta en la siguiente vuelta.
                self._warn_database_down(
                    "artwork: falló la lectura del barrido de %s (%s)",
                    entity.value,
                    type(exc).__name__,
                )
                return
            self._database_down_warned = False
            if len(ids) < SWEEP_PAGE_SIZE:
                self._sweep_kind_index += 1
                self._sweep_after = _SWEEP_START
            else:
                self._sweep_after = ids[-1]
            enqueued = [
                entity_id for entity_id in ids if self._queue.enqueue_sweep(entity, entity_id)
            ]
            if enqueued:
                return

    def _warn_database_down(self, message: str, *args: str) -> None:
        """Un aviso por caída: con la base caída el bucle reintenta cada 2 s."""
        if self._database_down_warned:
            return
        self._database_down_warned = True
        logger.warning(message, *args)

    async def run_once(self) -> float:
        """Trata a lo sumo una entidad y devuelve los segundos que hay que esperar."""
        if self._halted_until is not None:
            remaining = (self._halted_until - self._clock()).total_seconds()
            if remaining > 0:
                return remaining
            self._halted_until = None
        key = self._queue.peek()
        if key is None:
            await self._load_sweep_page()
            key = self._queue.peek()
        if key is None:
            return CALL_INTERVAL_SECONDS
        entity, entity_id = key
        provider_called = False
        try:
            lookup = await self._store.lookup(entity, entity_id)
            self._database_down_warned = False
            if lookup is None:
                # Sin llamada al proveedor no hay ritmo que guardar (§1.4).
                self._failing_key = None
                self._queue.settle(key)
                return 0.0
            try:
                keyring = self._store.keyring()
            except ConfigurationError as exc:
                # Como una caída: ni se gasta la llamada al proveedor ni se pierde la clave,
                # y no cuenta para el tope por clave.
                self._warn_keyring_unavailable(type(exc).__name__)
                return CALL_INTERVAL_SECONDS
            provider_called = True
            await self._resolve(entity, entity_id, lookup, keyring)
        except RateLimited:
            # La entidad se queda en la cola: un 429 no consume nada.
            self._halted_until = self._clock() + timedelta(seconds=RATE_LIMIT_BRAKE_SECONDS)
            logger.warning(
                "artwork: el proveedor limita el ritmo; la resolución perezosa para %s s",
                int(RATE_LIMIT_BRAKE_SECONDS),
            )
            return RATE_LIMIT_BRAKE_SECONDS
        except DatabaseUnavailableError as exc:
            # Sólo cuentan los fallos posteriores a la llamada al proveedor: son los que la
            # repiten. Una caída real antes de ella no gasta nada y no debe descartar claves.
            if provider_called:
                if self._failing_key == key:
                    self._failing_count += 1
                else:
                    self._failing_key = key
                    self._failing_count = 1
            if provider_called and self._failing_count >= MAX_CONSECUTIVE_DATABASE_FAILURES:
                # Un fallo de la fila (no de la conexión) repetiría la llamada al proveedor
                # cada 2 s para siempre y bloquearía el barrido: se descarta la clave.
                logger.warning(
                    "artwork: se descarta %s tras %s fallos seguidos de la base de datos (%s)",
                    entity.value,
                    self._failing_count,
                    type(exc).__name__,
                )
                self._failing_key = None
                self._queue.settle(key)
                return CALL_INTERVAL_SECONDS
            # Falla la base, no la entidad: la clave sigue en la cabeza de su carril (en el
            # barrido el cursor ya pasó de ella y no volvería hasta reiniciar). Reintentar
            # contra la base no es el bucle infinito sobre la misma entidad del caso siguiente.
            self._warn_database_down(
                "artwork: la base de datos no respondió al tratar %s (%s)",
                entity.value,
                type(exc).__name__,
            )
            return CALL_INTERVAL_SECONDS
        except Exception as exc:
            # Cualquier otro fallo descarta esa entidad: si se quedara en la cabeza, el
            # bucle repetiría para siempre la misma llamada. Vuelve a encolarse al servirla.
            logger.warning("artwork: no se resolvió %s (%s)", entity.value, type(exc).__name__)
        self._database_down_warned = False
        self._failing_key = None
        self._queue.settle(key)
        return CALL_INTERVAL_SECONDS

    def _warn_keyring_unavailable(self, error_name: str) -> None:
        """Un aviso por proceso; nunca material del llavero."""
        if self._keyring_warned:
            return
        self._keyring_warned = True
        logger.warning(
            "artwork: el llavero no está disponible (%s); no se rellenan carátulas hasta que lo esté",
            error_name,
        )

    async def _resolve(
        self, entity: BackfillEntity, entity_id: UUID, lookup: _Lookup, keyring: Keyring
    ) -> None:
        images = await asyncio.wait_for(
            self._fetch_images(entity, lookup.provider_id), PROVIDER_CALL_TIMEOUT_SECONDS
        )
        source = largest_image_source(images, lookup.kind)
        if source is None:
            if entity is BackfillEntity.TRACK:
                await self._store.release_albums_of_track(entity_id, keyring)
            return
        # Fuera de cualquier transacción: `upsert_sources` abre la suya.
        artwork_ids = await self._artwork_store.upsert_sources([source])
        for artwork_id in artwork_ids.values():
            await self._store.fill_if_null(entity, entity_id, artwork_id, keyring)

    async def _fetch_images(
        self, entity: BackfillEntity, provider_id: str
    ) -> tuple[ImageRef, ...]:
        provider = self._provider_factory()
        if entity is BackfillEntity.TRACK:
            return (await provider.get_song_details(provider_id)).images
        if entity is BackfillEntity.SAVED_EXTERNAL_ALBUM:
            album = await provider.get_album(provider_id)
            return album.images if album is not None else ()
        return (await provider.get_artist(provider_id)).images

    async def run_forever(self) -> None:
        await self._fill_albums_once()
        while True:
            await self._sleep(await self.run_once())

    async def _fill_albums_once(self) -> None:
        # Un fallo de la base no debe impedir la resolución perezosa que viene después.
        try:
            filled = await self._store.fill_albums_from_tracks()
        except ConfigurationError as exc:
            # Se omite la pasada entera (no se rellena sin alias); la resolución perezosa sigue.
            self._warn_keyring_unavailable(type(exc).__name__)
            return
        except Exception as exc:
            logger.warning(
                "artwork: falló la pasada de álbumes al arrancar (%s)", type(exc).__name__
            )
            return
        logger.info("artwork: %s álbumes rellenados desde sus pistas", filled)
