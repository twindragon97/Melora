"""Búsqueda externa: el bloque `not_on_your_server_yet` de `GET /search` (M7 S13).

`m7-search.md` §3.1 y §4.3 punto 2. Dado un usuario, una consulta ya normalizada
y un `type`, llama al proveedor **solo para los tipos pedidos** y devuelve las
filas externas más el `external.status`. Sin endpoint: lo monta S14.

**Dos pasos (§4.3 punto 8).** `fetch` espera al proveedor y no recibe conexión;
`cross` cruza las pistas con el catálogo y sí la recibe. Así la ruta no retiene
una conexión del pool durante los hasta 5 s de espera al proveedor.

**Un fallo nunca sale como excepción.** S14 responde 200 con lo local pase lo
que pase, así que aquí se traduce todo `ProviderError`:

- `UpstreamUnavailable` y `UpstreamChanged` -> `unavailable`, **sin reintentar**
  (§4.3 punto 2: la consulta se reescribe en cada pulsación, un reintento solo
  multiplica llamadas a un proveedor que ya falló).
- `RateLimited` del proveedor -> `rate_limited`.
- Límite por usuario lleno -> `rate_limited` **sin llamar al proveedor**.

**Fallo parcial (decisión de esta pieza).** Con `type=all` se llama a tres
métodos; si uno falla y otro no, el resultado es `status` del peor y los tres
bloques **vacíos**, tal como fija §3.1 («con algo distinto de `ok`, los bloques
`not_on_your_server_yet` vienen vacíos»). Devolver lo que sí llegó sería más
útil, pero contradice el contrato que el cliente (C3) ya parsea; cambiarlo es
una línea aquí y una frase en la especificación. El peor es `unavailable`
(algo roto) por encima de `rate_limited` (algo que pasa solo).

**Límite por usuario.** Reutiliza `RefreshSessionRateLimiter`, que ya es un
contador de ventana fija por clave de texto con tope de memoria; solo su nombre
habla de sesiones. La clave es el `user_id`, así que un usuario no gasta el cupo
de otro. Una búsqueda cuenta **una** vez aunque llame a tres métodos: el cupo
mide lo que el usuario hace, no lo que cuesta al proveedor. Vive en memoria de un
proceso `api` (mismo límite conocido que `rate_limit.py`).

**Privacidad.** Ningún registro lleva el texto de la consulta.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace
from enum import StrEnum
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncConnection

from melora.interfaces.http.album_audio_substitution import substitute_audio_versions
from melora.interfaces.http.external_track_filter import (
    ExternalTrackRow,
    SplitTracks,
    split_external_tracks,
)
from melora.interfaces.http.refresh_session_rate_limit import RefreshSessionRateLimiter
from melora.providers.catalog import (
    DEFAULT_LANGUAGE,
    MUSIC_VIDEO_TYPE,
    AlbumDetail,
    AlbumRef,
    ArtistPage,
    CandidateTrack,
    ExternalArtistRef,
    GenreKey,
    MusicCatalogProvider,
)
from melora.providers.errors import ProviderError, RateLimited

logger = logging.getLogger(__name__)

DEFAULT_RATE_LIMIT_PER_MINUTE = 60
DEFAULT_RESULTS_PER_TYPE = 10


class SearchType(StrEnum):
    ALL = "all"
    SONGS = "songs"
    ARTISTS = "artists"
    ALBUMS = "albums"


class ExternalStatus(StrEnum):
    OK = "ok"
    UNAVAILABLE = "unavailable"
    RATE_LIMITED = "rate_limited"
    # El proveedor contestó que el recurso no existe. Solo `fetch_album` lo
    # produce, y solo ante una señal inequívoca; ante la duda es `UNAVAILABLE`.
    # Nunca se serializa al cliente: las rutas lo muestran como `unavailable`.
    NOT_FOUND = "not_found"


@dataclass(frozen=True, slots=True)
class ExternalSearchSettings:
    """`rate_limit_per_minute`: búsquedas externas por usuario y minuto.

    60 cubre teclear con espera de 300 ms en el cliente (~3 por segundo en
    ráfaga, pocas ráfagas por minuto) sin dejar que un cliente roto o un abuso
    agote el cupo del proveedor, que es compartido por todos los usuarios.
    """

    rate_limit_per_minute: int = DEFAULT_RATE_LIMIT_PER_MINUTE
    results_per_type: int = DEFAULT_RESULTS_PER_TYPE


@dataclass(frozen=True, slots=True)
class ExternalSearchResult:
    status: ExternalStatus
    tracks: tuple[ExternalTrackRow, ...] = ()
    # Pistas del proveedor que ya son del catálogo visible, en su orden. La ruta
    # las añade a «on your server» si la búsqueda local no las trajo (M7 revisión (a) M1).
    catalog_track_ids: tuple[UUID, ...] = ()
    artists: tuple[ExternalArtistRef, ...] = ()
    albums: tuple[AlbumRef, ...] = ()


@dataclass(frozen=True, slots=True)
class FetchedExternal:
    """Lo que dijo el proveedor, aún sin cruzar con el catálogo.

    Con `status` distinto de `ok` todo lo demás va vacío.
    """

    status: ExternalStatus
    candidates: tuple[CandidateTrack, ...] = ()
    artists: tuple[ExternalArtistRef, ...] = ()
    albums: tuple[AlbumRef, ...] = ()

    @property
    def needs_crossing(self) -> bool:
        return self.status is ExternalStatus.OK and bool(self.candidates)


@dataclass(frozen=True, slots=True)
class FetchedAlbum:
    """Lo que dijo el proveedor sobre un álbum; con `status` distinto de `ok`, `album` es `None`."""

    status: ExternalStatus
    album: AlbumDetail | None = None
    # Falso solo si la sustitución de videoclips por audio falló con un
    # `ProviderError` y las pistas son las originales. Verdadero también cuando
    # no hacía falta sustituir.
    audio_versions_resolved: bool = True


@dataclass(frozen=True, slots=True)
class FetchedArtist:
    """Lo que dijo el proveedor sobre un artista; con `status` distinto de `ok`, `artist` es `None`."""

    status: ExternalStatus
    artist: ArtistPage | None = None


@dataclass(frozen=True, slots=True)
class FetchedGenre:
    """Lo que dijo el proveedor sobre un género, sin cruzar; con `status` distinto de `ok`, vacío."""

    status: ExternalStatus
    candidates: tuple[CandidateTrack, ...] = ()


class _Failure(StrEnum):
    UNAVAILABLE = "unavailable"
    RATE_LIMITED = "rate_limited"


async def _fetch[T](is_wanted: bool, call: Callable[[], Awaitable[T]]) -> T | _Failure | None:
    """`None` si el tipo no se pidió (no se llama al proveedor)."""
    if not is_wanted:
        return None
    try:
        return await call()
    except RateLimited:
        return _Failure.RATE_LIMITED
    except ProviderError:
        return _Failure.UNAVAILABLE


class ExternalSearchService:
    def __init__(
        self,
        provider: MusicCatalogProvider,
        settings: ExternalSearchSettings | None = None,
        limiter: RefreshSessionRateLimiter | None = None,
    ) -> None:
        self._provider = provider
        self._settings = settings or ExternalSearchSettings()
        self._limiter = limiter or RefreshSessionRateLimiter(
            limit_per_minute=self._settings.rate_limit_per_minute
        )

    async def fetch(
        self, *, user_id: UUID, query: str, search_type: SearchType
    ) -> FetchedExternal:
        """Primer paso, **sin conexión**: limitador, proveedor y traducción de fallos.

        Puede tardar hasta el cupo del executor (ADR-0020 §6.1); por eso no
        recibe conexión: el llamador no debe tener ninguna prestada mientras espera.
        """
        allowed, _retry_after = self._limiter.hit(str(user_id))
        if not allowed:
            return FetchedExternal(status=ExternalStatus.RATE_LIMITED)

        limit = self._settings.results_per_type
        wants_all = search_type is SearchType.ALL
        songs, artists, albums = await asyncio.gather(
            _fetch(
                wants_all or search_type is SearchType.SONGS,
                lambda: self._provider.search_tracks(query, limit=limit),
            ),
            _fetch(
                wants_all or search_type is SearchType.ARTISTS,
                lambda: self._provider.search_artists(query, limit=limit),
            ),
            _fetch(
                wants_all or search_type is SearchType.ALBUMS,
                lambda: self._provider.search_albums(query, limit=limit),
            ),
        )

        failures = {r for r in (songs, artists, albums) if isinstance(r, _Failure)}
        if failures:
            worst = (
                ExternalStatus.UNAVAILABLE
                if _Failure.UNAVAILABLE in failures
                else ExternalStatus.RATE_LIMITED
            )
            return FetchedExternal(status=worst)

        return FetchedExternal(
            status=ExternalStatus.OK,
            candidates=songs or (),  # type: ignore[arg-type]  # sin fallos: tupla o None
            artists=artists or (),  # type: ignore[arg-type]
            albums=albums or (),  # type: ignore[arg-type]
        )

    async def fetch_album(self, *, user_id: UUID, browse_id: str) -> FetchedAlbum:
        """Página externa de álbum (M7 S21), **sin conexión** y con el cupo de la búsqueda.

        `browse_id` ya viene validado por la ruta. Un álbum inexistente (`None`
        o `KeyError` traducido) y un fallo del proveedor son lo mismo para el
        cliente: `unavailable` (m7-search §3.1.1). Para quien llama sí se
        distinguen: `NOT_FOUND` es solo `None` del proveedor (404 explícito);
        `ProviderError` y cualquier respuesta rota son `UNAVAILABLE`.
        """
        allowed, _retry_after = self._limiter.hit(str(user_id))
        if not allowed:
            return FetchedAlbum(status=ExternalStatus.RATE_LIMITED)
        return await self._read_album(browse_id)

    async def fetch_album_for_refresh(self, *, browse_id: str) -> FetchedAlbum:
        """La misma lectura que `fetch_album` para el refresco de una copia (D-257 §3.3).

        **No toca el cupo por usuario**: el refresco no lo inicia el usuario y no debe
        gastarle ni quitarle búsquedas. Su tope es `AlbumRefreshBudget`, de quien llama.
        """
        return await self._read_album(browse_id)

    async def _read_album(self, browse_id: str) -> FetchedAlbum:
        try:
            album = await self._provider.get_album(browse_id)
        except RateLimited:
            return FetchedAlbum(status=ExternalStatus.RATE_LIMITED)
        except ProviderError:
            return FetchedAlbum(status=ExternalStatus.UNAVAILABLE)
        if album is None:
            return FetchedAlbum(status=ExternalStatus.NOT_FOUND)
        resolved_album, audio_versions_resolved = await self._with_audio_versions(album)
        return FetchedAlbum(
            status=ExternalStatus.OK,
            album=resolved_album,
            audio_versions_resolved=audio_versions_resolved,
        )

    async def _with_audio_versions(self, album: AlbumDetail) -> tuple[AlbumDetail, bool]:
        """Cambia los videoclips por su audio (ADR-0021 §1); si falla, el álbum tal cual.

        Devuelve el álbum y si las versiones de audio quedaron resueltas: `False`
        solo cuando la llamada falló con `ProviderError`.

        Segunda llamada de la misma página: no cuenta otro golpe del cupo.
        """
        has_music_video = any(t.video_type == MUSIC_VIDEO_TYPE for t in album.tracks)
        if not has_music_video or album.audio_playlist_id is None:
            return album, True
        try:
            audio_tracks = await self._provider.get_album_audio_tracks(
                album.audio_playlist_id,
                expected_count=len(album.tracks),
                fallback_artists=album.artists,
            )
        except ProviderError:
            return album, False
        return replace(album, tracks=substitute_audio_versions(album.tracks, audio_tracks)), True

    async def fetch_artist(
        self, *, user_id: UUID, browse_id: str, language: str = DEFAULT_LANGUAGE
    ) -> FetchedArtist:
        """Página externa de artista (M7 S22): como `fetch_album`, mismo cupo, sin conexión.

        No hay caché de páginas externas, así que el idioma no puede servir una
        página de otro. Si se añade una, su clave debe incluirlo.
        """
        allowed, _retry_after = self._limiter.hit(str(user_id))
        if not allowed:
            return FetchedArtist(status=ExternalStatus.RATE_LIMITED)
        try:
            artist = await self._provider.get_artist(browse_id, language=language)
        except RateLimited:
            return FetchedArtist(status=ExternalStatus.RATE_LIMITED)
        except ProviderError:
            return FetchedArtist(status=ExternalStatus.UNAVAILABLE)
        return FetchedArtist(status=ExternalStatus.OK, artist=artist)

    async def fetch_genre(self, *, user_id: UUID, genre: GenreKey) -> FetchedGenre:
        """Página de género (M7 S15): como `fetch_album`, mismo cupo, sin conexión."""
        allowed, _retry_after = self._limiter.hit(str(user_id))
        if not allowed:
            return FetchedGenre(status=ExternalStatus.RATE_LIMITED)
        try:
            candidates = await self._provider.get_genre_tracks(genre)
        except RateLimited:
            return FetchedGenre(status=ExternalStatus.RATE_LIMITED)
        except ProviderError:
            return FetchedGenre(status=ExternalStatus.UNAVAILABLE)
        return FetchedGenre(status=ExternalStatus.OK, candidates=candidates)

    async def cross(
        self, connection: AsyncConnection, *, user_id: UUID, fetched: FetchedExternal
    ) -> ExternalSearchResult:
        """Segundo paso, con una conexión corta: cruza las pistas con el catálogo."""
        if fetched.status is not ExternalStatus.OK:
            return ExternalSearchResult(status=fetched.status)
        split = await self._split_tracks(connection, user_id, fetched.candidates)
        return ExternalSearchResult(
            status=ExternalStatus.OK,
            tracks=split.external,
            catalog_track_ids=tuple(dict.fromkeys(m.track_id for m in split.catalog)),
            artists=fetched.artists,
            albums=fetched.albums,
        )

    async def _split_tracks(
        self,
        connection: AsyncConnection,
        user_id: UUID,
        candidates: tuple[CandidateTrack, ...],
    ) -> SplitTracks:
        if not candidates:
            return SplitTracks(catalog=(), external=())
        split = await split_external_tracks(connection, user_id=user_id, candidates=candidates)
        if not split.catalog and not split.external:
            # Si YouTube cambiara `videoType`, todo se descartaría en silencio y
            # la búsqueda parecería «sin resultados». Sin la consulta: privacidad.
            logger.warning(
                "búsqueda externa: el proveedor devolvió %d pistas y el filtro descartó todas",
                len(candidates),
            )
        return split

