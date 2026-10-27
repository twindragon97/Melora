"""Adaptador de YouTube Music: el único sitio donde se sabe qué es `ytmusicapi`.

ADR-0002 §2.1 y §5. Traduce las respuestas de la biblioteca al modelo de
`catalog.py` y sus fallos a los tipos de `errors.py`. Fuera de este módulo,
Melora no sabe que YouTube Music existe.

**Por qué cada llamada va a un hilo, y por qué no al de todos.** `ytmusicapi` es
síncrona y hace peticiones HTTP bloqueantes. Llamarla desde una corrutina
congelaría el bucle de eventos del proceso `api` entero -- no solo esta
petición: *todas*, incluido el *healthcheck*.

Pero el hilo **no** puede ser `asyncio.to_thread`, que es lo que hacía esto al
principio (hallazgo M11-3 de la auditoría). `to_thread` usa el ejecutor por
defecto del bucle, y ese ejecutor es compartido: ahí corre también el hasheo de
contraseñas. Medido saturando `min(32, cpu + 4)` hilos con búsquedas colgadas,
el login dejaba de responder -- una denegación de servicio sobre la
autenticación provocada por un proveedor externo lento, sin que nadie atacara
nada.

Así que cada llamada va por un `ThreadPoolExecutor` **propio** de esta instancia,
con un semáforo que limita la concurrencia y un `wait_for` que corta las que no
vuelven. Lo que se degrada cuando YouTube Music va mal es YouTube Music.

**Por qué la traducción es tan desconfiada.** `ytmusicapi` reconstruye una API
interna por ingeniería inversa (ADR-0002 §2: «API interna frágil»). Un campo
puede faltar, venir con otro tipo o cambiar de nombre sin aviso. Este módulo
asume que cualquier campo puede no estar, y cuando lo que falta impide construir
un candidato, **descarta ese candidato en vez de inventarlo**; cuando lo que
falla es la forma entera de la respuesta, lanza `UpstreamChanged`, que es una
rotura que hay que arreglar y no un reintento.
"""

from __future__ import annotations

import asyncio
import logging
import re
import unicodedata
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
from typing import Any, Callable, NoReturn, TypeVar

from ytmusicapi.exceptions import YTMusicServerError

from melora.providers.catalog import (
    ALBUM_BROWSE_ID_PATTERN,
    DEFAULT_LANGUAGE,
    AlbumDetail,
    AlbumRef,
    ArtistPage,
    ArtistRef,
    CandidateTrack,
    ExternalArtistRef,
    GenreKey,
    ImageRef,
    SearchKind,
    SongDetails,
    resolve_language,
)
from melora.providers.artwork_url import strip_size_suffix
from melora.providers.errors import (
    ProviderError,
    RateLimited,
    UpstreamChanged,
    UpstreamUnavailable,
)

logger = logging.getLogger(__name__)

_T = TypeVar("_T")

#: Textos que YouTube Music usa para marcar un resultado como no disponible en
#: la respuesta cruda. Se comprueba el booleano `isAvailable`; esto es para los
#: casos en que llega como cadena, que `ytmusicapi` no normaliza siempre.
_FALSE_STRINGS = frozenset({"false", "0", "no"})

#: Topes de lo que se acepta de una respuesta. **El `limit` que se pide es una
#: petición, no un límite aplicado**: la auditoría de M11 pidió 5 candidatos y
#: recibió 200 000 en una respuesta fabricada, con títulos de 1 MB que costaban
#: 0,81 s de CPU cada uno **en el bucle de eventos** al analizarlos. Un
#: proveedor que miente sobre el tamaño no debe poder decidir cuánto trabaja
#: Melora.
_MAX_ROWS = 100
_MAX_TEXT_LENGTH = 500

#: Tope de la descripción del artista (m10-v2-design §C.1), elipsis incluida.
_MAX_DESCRIPTION_LENGTH = 2_000
_DESCRIPTION_ELLIPSIS = "…"
#: Cuánto texto crudo se examina: acota el coste en el bucle de eventos.
_MAX_RAW_DESCRIPTION_LENGTH = 4 * _MAX_DESCRIPTION_LENGTH
_INLINE_WHITESPACE = re.compile(r"[^\S\n]+")
_SPACES_AROUND_NEWLINE = re.compile(r" ?\n ?")
_PARAGRAPH_RUN = re.compile(r"\n{3,}")

#: Un `videoId` de YouTube son once caracteres de un alfabeto conocido. Antes
#: solo se exigía `len >= 11`, sin cota superior: entraba una cadena de dos
#: millones de caracteres que después abortaba la transacción contra el índice
#: btree (`54000`), y esa transacción es la misma que la operación del usuario.
_VIDEO_ID_PATTERN = re.compile(r"[A-Za-z0-9_-]{11}")

#: `playabilityStatus.status` de un vídeo reproducible; sin `videoDetails` solo se
#: tolera cualquier otro estado (vídeo desconocido o retirado).
_PLAYABLE_STATUS = "OK"

#: Por encima de esto no es un número que signifique nada, y `int()` aborta por
#: encima de 4300 dígitos. Se corta mucho antes.
_MAX_DIGITS = 12

#: El filtro de `ytmusicapi` para cada estante. `None` **no** es un descuido:
#: es la búsqueda sin filtro, la única que incluye la tarjeta *Top result*.
_SEARCH_FILTERS: dict[SearchKind, str | None] = {
    SearchKind.TOP: None,
    SearchKind.SONGS: "songs",
    SearchKind.VIDEOS: "videos",
}

#: Frases que de verdad indican límite de ritmo. Con frontera de palabra, por
#: el mismo motivo que el léxico negativo la lleva (§5.2 [MEL]).
_RATE_LIMIT_PHRASE = re.compile(
    r"\b(?:too many requests|rate[ -]?limit(?:ed|ing)?|quota exceeded)\b"
)

_AUDIO_PLAYLIST_ID_PATTERN = re.compile(r"^OLAK5uy_[A-Za-z0-9_-]{20,64}$", re.ASCII)
# Margen sobre el número de pistas esperado: la lista puede traer alguna fila
# de más y nunca se pide sin tope (`limit=None` recorre la lista entera).
_AUDIO_PLAYLIST_LIMIT_MARGIN = 5

#: El identificador de artista: `UC` más 22 caracteres. Medido con ytmusicapi
#: 1.12.3 sobre 14 filas de «AC/DC» (todas de 24 caracteres, alguna con `_` o `-`
#: justo tras el prefijo). Longitud exacta, como el `videoId`.
_ARTIST_BROWSE_ID_PATTERN = re.compile(r"^UC[A-Za-z0-9_-]{22}$")

#: El `params` de cada género en `get_mood_categories`. **No dependen del
#: idioma**: medido el 2026-10-15 con ytmusicapi 1.12.3 en es/ES, en/US, de/DE y
#: fr/FR, Rock, Metal y Clásica devuelven el mismo `params` aunque el título
#: cambie («Clásica», «Classical», «Klassische Musik», «Classique»). Por eso no
#: se llama a `get_mood_categories` ni se busca por título: costaría una
#: petición más y atar el lector al idioma. Si YouTube los cambia, la página
#: deja de tener la forma esperada y el lector lanza `UpstreamChanged`.
_GENRE_PARAMS: dict[GenreKey, str] = {
    GenreKey.ROCK: "ggMPOg1uXzJKTm5jUEZ5Uzlu",
    GenreKey.METAL: "ggMPOg1uXzdlSXhKZ0hMV1Z4",
    GenreKey.CLASSICAL: "ggMPOg1uX1N4VmduTmdUR3dm",
}

#: Hilos y peticiones simultáneas contra el proveedor. Pequeño a propósito: el
#: upstream tampoco agradece más, y lo que se está acotando es cuánto puede
#: ocupar la frontera externa.
_DEFAULT_MAX_CONCURRENCY = 4

#: Un upstream que acepta la conexión y no responde nunca ocuparía un hilo para
#: siempre. El `wait_for` libera la corrutina; el hilo lo libera el timeout de
#: red de la propia librería, que no controlamos -- de ahí que el executor sea
#: propio: aunque un hilo se quede colgado, no es un hilo de la autenticación.
_DEFAULT_TIMEOUT_S = 15.0

#: Plazas de las `_DEFAULT_MAX_CONCURRENCY` que pueden ocupar los clics del
#: usuario (`get_song_details`, ADR-0020 §6.1). Así, por proceso, los clics
#: nunca ocupan más de una y la búsqueda conserva el resto.
_CLICK_SLOTS = 1

#: Timeout de un clic, **espera del cupo incluida**: un usuario que pulsa una
#: pista no espera los 15 s de una búsqueda.
_DEFAULT_CLICK_TIMEOUT_S = 5.0


def _raise_reclassified(exc: Exception, what: str) -> NoReturn:
    """Traduce un fallo de la llamada; ver `YouTubeMusicCatalogProvider._call`."""
    message = str(exc).lower()
    # `"rate"` como subcadena suelta era el hallazgo CR-10: aparece dentro de
    # «gene**rate**», «mode**rate**», «sepa**rate**», así que cualquier fallo del
    # upstream con esas palabras se clasificaba como límite de ritmo. La política
    # de reintento de §8.4 es distinta para cada uno -- pausa y circuit breaker
    # frente a backoff --, así que la confusión no es cosmética.
    if "429" in message or _RATE_LIMIT_PHRASE.search(message):
        logger.warning("proveedor limitando el ritmo en %s", what)
        raise RateLimited(f"YouTube Music limita el ritmo ({what}).") from exc
    logger.warning("fallo del proveedor en %s: %s", what, type(exc).__name__)
    raise UpstreamUnavailable(
        f"No se pudo consultar YouTube Music ({what}): {type(exc).__name__}."
    ) from exc


def _is_http_not_found(cause: BaseException | None) -> bool:
    """Un HTTP 404 explícito del upstream: la única señal fiable de «no existe».

    Un `KeyError` de `ytmusicapi` (cuerpo 200 sin la forma esperada) es
    indistinguible de un cambio del upstream, y un 400 puede ser una petición
    mal formada por un cambio de la API: ninguno cuenta como «no existe».
    """
    return isinstance(cause, YTMusicServerError) and str(cause).startswith(
        "Server returned HTTP 404"
    )


class YouTubeMusicCatalogProvider:
    """Implementación de `MusicCatalogProvider` sobre `ytmusicapi`.

    El cliente se recibe ya construido en vez de crearse aquí: así una prueba
    puede pasar un doble sin tocar la red, y la construcción real (con su sesión,
    sus cabeceras y su configuración) vive en el arranque, que es donde se
    pueden leer los ajustes.
    """

    def __init__(
        self,
        client: Any,
        *,
        client_for_language: Callable[[str], Any] | None = None,
        max_concurrency: int = _DEFAULT_MAX_CONCURRENCY,
        timeout_s: float = _DEFAULT_TIMEOUT_S,
        click_timeout_s: float = _DEFAULT_CLICK_TIMEOUT_S,
    ) -> None:
        self._client = client
        # Sólo la página del artista pide idioma; sin esta fábrica, `client` sirve
        # para todos (los dobles de las pruebas).
        self._client_for_language = client_for_language
        self._timeout_s = timeout_s
        self._click_timeout_s = click_timeout_s
        # Executor **propio**, no el del bucle: ver `_call`. El número de hilos
        # y el semáforo son el mismo número a propósito -- más hilos que permisos
        # serían hilos que nunca se usan, y más permisos que hilos harían que el
        # semáforo no limitara nada.
        self._executor = ThreadPoolExecutor(
            max_workers=max_concurrency, thread_name_prefix="melora-provider"
        )
        self._slots = asyncio.Semaphore(max_concurrency)
        self._click_slots = asyncio.Semaphore(_CLICK_SLOTS)

    async def search_tracks(
        self,
        query: str,
        *,
        limit: int,
        kind: SearchKind = SearchKind.SONGS,
    ) -> tuple[CandidateTrack, ...]:
        # `filter=None` es la búsqueda **sin filtro**, la única que incluye la
        # tarjeta *Top result* (§3.2, etapa A). `ytmusicapi` la distingue de
        # `filter="songs"` justamente por pasar `None`.
        filtro = _SEARCH_FILTERS[kind]
        raw = await self._call(
            lambda: self._client.search(query, filter=filtro, limit=limit),
            what=f"search_tracks[{kind.value}]",
        )
        with _translation_errors_contained(f"search_tracks[{kind.value}]"):
            return tuple(
                candidate
                for row in _rows(raw, what="search_tracks")
                if (candidate := _track_from_row(row)) is not None
            )

    async def search_albums(self, query: str, *, limit: int) -> tuple[AlbumRef, ...]:
        raw = await self._call(
            lambda: self._client.search(query, filter="albums", limit=limit),
            what="search_albums",
        )
        with _translation_errors_contained("search_albums"):
            return tuple(
                album
                for row in _rows(raw, what="search_albums")
                if (album := _album_ref_from_row(row)) is not None
                and ALBUM_BROWSE_ID_PATTERN.fullmatch(album.browse_id)
            )

    async def search_artists(
        self, query: str, *, limit: int
    ) -> tuple[ExternalArtistRef, ...]:
        raw = await self._call(
            lambda: self._client.search(query, filter="artists", limit=limit),
            what="search_artists",
        )
        with _translation_errors_contained("search_artists"):
            return tuple(
                artist
                for row in _rows(raw, what="search_artists")
                if (artist := _external_artist_from_row(row)) is not None
            )

    async def duration_of(self, video_id: str) -> int | None:
        """`get_song(video_id).videoDetails.lengthSeconds` (D-112).

        Es la única fuente fiable de la duración de un vídeo suelto: los
        estantes de búsqueda la dan o no según cuál sea, y el del *Top result*
        no la da nunca.

        Cuesta **una llamada**, así que quien llama debe pedirla solo para los
        candidatos que ya hayan sobrevivido a los filtros: pedirla para los
        treinta candidatos crudos serían treinta llamadas para tirar
        veinticinco.
        """
        if not _VIDEO_ID_PATTERN.fullmatch(video_id):
            # Mismo criterio que el resto del adaptador: una fila con un
            # identificador que no tiene la forma de uno se descarta en vez de
            # mandarse al proveedor.
            return None

        payload = await self._call(
            lambda: self._client.get_song(video_id),
            what=f"get_song[{video_id}]",
        )
        with _translation_errors_contained(f"get_song[{video_id}]"):
            details = (payload or {}).get("videoDetails") or {}
            # Por `_duration_s` y no leyendo el entero a pelo: esa funcion ya
            # aplica la regla de que un cero significa «no lo se» y no «dura
            # cero», que es lo que §13.1 necesita poder distinguir.
            return _duration_s({"duration_seconds": details.get("lengthSeconds")})

    async def get_song_details(self, video_id: str) -> SongDetails:
        """Un `get_song` traducido con desconfianza (M7 S6). No decide nada (D-153).

        A diferencia de `duration_of`, un `video_id` mal formado **lanza**: aquí
        el id viene del cliente, y devolver algo vacío lo haría pasar por un
        vídeo sin datos.
        """
        # `fullmatch` y no `match` con `$`: este último acepta un salto de línea
        # final. Sin E/S: se valida antes de tocar el cliente.
        _require_browse_id(video_id, _VIDEO_ID_PATTERN)
        payload = await self._call_click(
            lambda: self._client.get_song(video_id),
            what="get_song_details",
        )
        with _translation_errors_contained("get_song_details"):
            if not isinstance(payload, dict):
                raise UpstreamChanged("get_song_details no devolvió un objeto.")
            playability = payload.get("playabilityStatus")
            playability_status = (
                _text(playability.get("status")) if isinstance(playability, dict) else None
            )
            details = payload.get("videoDetails")
            if details is None and playability_status not in (None, _PLAYABLE_STATUS):
                # Vídeo desconocido o retirado: el proveedor responde solo con
                # `{"playabilityStatus": {"status": "ERROR", ...}}`. No es una
                # integración rota: es un vídeo que no se puede dar de alta, y
                # `plan_materialization` lo rechaza por su estado de reproducción.
                # `OK` sin `videoDetails` no entra aquí: sería una rotura del proveedor.
                return SongDetails(
                    video_id=video_id,
                    title=None,
                    author=None,
                    duration_s=None,
                    video_type=None,
                    playability_status=playability_status,
                )
            if not isinstance(details, dict):
                raise UpstreamChanged("get_song_details sin `videoDetails`.")
            answered_id = _text(details.get("videoId"))
            # Datos de otro vídeo: sin título ni autor, para que el alta los
            # rechace como incompletos en vez de darlos de alta bajo el id pedido.
            is_other_video = answered_id is not None and answered_id != video_id
            channel_id = _text(details.get("channelId"))
            if is_other_video or channel_id is None or not is_artist_browse_id(channel_id):
                channel_id = None
            return SongDetails(
                video_id=video_id,
                title=None if is_other_video else _text(details.get("title")),
                author=None if is_other_video else _text(details.get("author")),
                duration_s=_duration_s({"duration_seconds": details.get("lengthSeconds")}),
                video_type=_text(details.get("musicVideoType")),
                playability_status=playability_status,
                channel_id=channel_id,
                images=(
                    ()
                    if is_other_video
                    else _images_from(_dig(details, "thumbnail", "thumbnails"))
                ),
            )

    async def get_first_artist_credit(self, video_id: str) -> ArtistRef | None:
        """`get_watch_playlist(videoId, limit=1)` -> `tracks[0].artists[0]`.

        Sin juicio sobre el canal: solo devuelve el crédito si trae un id de
        artista con forma válida y la pista devuelta es el vídeo pedido (la
        radio puede arrancar en otro). Quien lo usa compara el id con el canal.
        """
        _require_browse_id(video_id, _VIDEO_ID_PATTERN)
        payload = await self._call_click(
            lambda: self._client.get_watch_playlist(videoId=video_id, limit=1),
            what="get_watch_playlist",
        )
        with _translation_errors_contained("get_watch_playlist"):
            if not isinstance(payload, dict):
                raise UpstreamChanged("get_watch_playlist no devolvió un objeto.")
            tracks = payload.get("tracks")
            if not isinstance(tracks, list) or not tracks or not isinstance(tracks[0], dict):
                return None
            first = tracks[0]
            if _text(first.get("videoId")) != video_id:
                return None
            credits = _artists_from(first.get("artists"))
            if not credits:
                return None
            credit = credits[0]
            if credit.provider_id is None or not is_artist_browse_id(credit.provider_id):
                return None
            return credit

    async def get_album(self, browse_id: str) -> AlbumDetail | None:
        # El resolvedor lo saca de `search_albums`; la página externa de álbum
        # (M7 S21) lo recibirá del cliente, que es inyección de parámetro hacia
        # el upstream si no se valida aquí (M11-9). Sin E/S.
        _require_browse_id(browse_id, ALBUM_BROWSE_ID_PATTERN)
        try:
            raw = await self._call(
                lambda: self._client.get_album(browse_id),
                what="get_album",
            )
        except UpstreamUnavailable as exc:
            if _is_http_not_found(exc.__cause__):
                return None
            raise
        if raw is None:
            return None
        with _translation_errors_contained("get_album"):
            if not isinstance(raw, dict):
                raise UpstreamChanged(
                    f"get_album devolvió {type(raw).__name__} en vez de un objeto."
                )

            album_artists = _artists_from(raw.get("artists"))
            tracks = tuple(
                candidate
                for row in _rows(raw.get("tracks") or (), what="get_album.tracks")
                # Las pistas de un álbum de un solo artista no repiten el
                # crédito: viene en el álbum. Sin este relevo, verificar el
                # artista en la etapa E (D-108) rechazaría discos enteros por un
                # dato que el proveedor sí da, solo que un nivel más arriba.
                if (candidate := _track_from_row(row, fallback_artists=album_artists))
                is not None
            )
            return AlbumDetail(
                browse_id=browse_id,
                title=_text(raw.get("title")) or "",
                artists=album_artists,
                year=_year(raw.get("year")),
                tracks=tracks,
                audio_playlist_id=_audio_playlist_id(raw.get("audioPlaylistId")),
                images=_images_from(raw.get("thumbnails")),
            )

    async def get_album_audio_tracks(
        self,
        playlist_id: str,
        *,
        expected_count: int,
        fallback_artists: tuple[ArtistRef, ...],
    ) -> tuple[CandidateTrack, ...]:
        """Las grabaciones de audio de un álbum, en orden (ADR-0021 §1).

        `playlist_id` es el `audioPlaylistId` de `get_album`; se valida antes de
        llamar (sin E/S si no casa), igual que el `browse_id`.
        """
        _require_browse_id(playlist_id, _AUDIO_PLAYLIST_ID_PATTERN)
        raw = await self._call(
            lambda: self._client.get_playlist(
                playlist_id, limit=expected_count + _AUDIO_PLAYLIST_LIMIT_MARGIN
            ),
            what="get_album_audio_tracks",
        )
        with _translation_errors_contained("get_album_audio_tracks"):
            if not isinstance(raw, dict):
                raise UpstreamChanged(
                    f"get_playlist devolvió {type(raw).__name__} en vez de un objeto."
                )
            return tuple(
                candidate
                for row in _rows(raw.get("tracks"), what="get_playlist.tracks")
                if (candidate := _track_from_row(row, fallback_artists=fallback_artists))
                is not None
            )

    async def get_genre_tracks(self, genre: GenreKey) -> tuple[CandidateTrack, ...]:
        """Las canciones de la página de un género (M7 S9, D-151).

        **Por qué no `get_mood_playlists`:** con ytmusicapi 1.12.3 lanza
        `KeyError` para todos los géneros, porque la página ya trae canciones
        sueltas que su analizador no espera. Se lee la respuesta cruda con
        `_send_request` (método privado de la librería; es lo único que sirve y
        está contenido aquí) y se analiza con `_genre_song_rows`.
        """
        params = _GENRE_PARAMS[genre]
        raw = await self._call(
            lambda: self._client._send_request(
                "browse",
                {"browseId": "FEmusic_moods_and_genres_category", "params": params},
            ),
            what=f"get_genre_tracks[{genre.value}]",
        )
        with _translation_errors_contained(f"get_genre_tracks[{genre.value}]"):
            rows = _genre_song_rows(raw)
            tracks: list[CandidateTrack] = []
            seen: set[str] = set()
            for row in rows:
                candidate = _genre_track_from_row(row)
                if candidate is None or candidate.video_id in seen:
                    continue
                seen.add(candidate.video_id)
                tracks.append(candidate)
            if rows and not tracks:
                raise UpstreamChanged("La página de género no trae canciones legibles.")
            return tuple(tracks)

    async def get_artist(
        self, browse_id: str, *, language: str = DEFAULT_LANGUAGE
    ) -> ArtistPage:
        """La página de un artista (M7 S20); lleva las imágenes normalizadas (M27).

        `browse_id` inválido lanza `UpstreamChanged` **sin llamar** a ytmusicapi.

        **Artista inexistente (medido el 2026-10-14, ytmusicapi 1.12.3, red
        real):** un `browse_id` de formato válido que no existe
        (`UC` + 22 caracteres inventados) **lanza `builtins.KeyError`** ("Unable
        to find 'contents' using path [...]"): YouTube contesta 200 con un
        cuerpo sin `contents` y la librería no lo distingue de una respuesta
        rota. No devuelve `None` ni una forma parcial. `_call` lo reclasifica
        como `UpstreamUnavailable`, de modo que **un inexistente es
        indistinguible de una caída o de un cambio del upstream**: no hay un
        «inexistente claro», y S21/S22 solo pueden responder 200 `unavailable`,
        nunca 404, a menos que se añada otra señal.
        """
        _require_browse_id(browse_id, _ARTIST_BROWSE_ID_PATTERN)
        client = (
            self._client_for_language(resolve_language(language))
            if self._client_for_language is not None
            else self._client
        )
        raw = await self._call(
            lambda: client.get_artist(browse_id),
            what="get_artist",
        )
        with _translation_errors_contained("get_artist"):
            if not isinstance(raw, dict):
                raise UpstreamChanged(
                    f"get_artist devolvió {type(raw).__name__} en vez de un objeto."
                )
            name = _text(raw.get("name"))
            if not name:
                raise UpstreamChanged("get_artist devolvió una página sin nombre.")
            # Las filas de álbum de la página de artista llegan con `artists`
            # vacío (medido: 3 de 3), y los singles sin el campo: el artista de
            # la página es el crédito, así que se usa de relevo.
            return ArtistPage(
                browse_id=browse_id,
                name=name,
                monthly_listeners=_text(raw.get("monthlyListeners")),
                description=normalize_artist_description(raw.get("description")),
                top_tracks=tuple(
                    candidate
                    for row in _section_rows(raw, "songs")
                    if (candidate := _track_from_row(row)) is not None
                ),
                albums=_album_refs(_section_rows(raw, "albums"), fallback_artist=name),
                singles=_album_refs(_section_rows(raw, "singles"), fallback_artist=name),
                related=tuple(
                    artist
                    for row in _section_rows(raw, "related")
                    if (artist := _related_artist_from_row(row)) is not None
                ),
                images=_images_from(raw.get("thumbnails")),
            )

    async def _call(self, operation: Callable[[], _T], *, what: str) -> _T:
        """Ejecuta una llamada bloqueante fuera del bucle y traduce su fallo.

        La traducción es deliberadamente gruesa: `ytmusicapi` no expone una
        jerarquía de excepciones estable, así que se mira el texto. Es frágil, y
        por eso el caso por defecto es `UpstreamUnavailable` -- *transitorio* --
        en vez de `UpstreamChanged`: ante la duda, lo correcto es reintentar, no
        declarar rota la integración. Lo que nunca puede pasar es que un fallo
        salga de aquí como «no hay resultados».

        **El hilo no es `asyncio.to_thread`** (hallazgo M11-3 de la auditoría de
        seguridad). Ese usa el executor *por defecto* del bucle, que
        `identity/passwords.py` también usa para hashear y **verificar**
        contraseñas con Argon2. Unas pocas decenas de búsquedas colgadas lo
        agotaban y nadie podía iniciar sesión: una escalada de «el matching va
        lento» a «el servidor no autentica». Aquí el executor es propio, así que
        la frontera externa no puede consumir el presupuesto de hilos del que
        depende la autenticación.
        """
        try:
            async with self._slots:
                loop = asyncio.get_running_loop()
                return await asyncio.wait_for(
                    loop.run_in_executor(self._executor, operation),
                    timeout=self._timeout_s,
                )
        except asyncio.TimeoutError as exc:
            self._raise_timeout(exc, what, self._timeout_s)
        except Exception as exc:  # noqa: BLE001 -- se reclasifica, no se traga
            _raise_reclassified(exc, what)

    async def _call_click(self, operation: Callable[[], _T], *, what: str) -> _T:
        """Como `_call`, para un clic del usuario (ADR-0020 §6.1).

        Cupo propio, timeout corto que cubre también la espera del cupo, y los
        permisos se sueltan **cuando termina el hilo**, no cuando vence el
        timeout: con el proveedor colgado, cada clic nuevo tomaría la plaza y
        ocuparía otro hilo. Por eso `wait_for` espera sobre `shield`: el
        timeout corta la espera sin tocar la tarea del executor.
        """
        try:
            return await asyncio.wait_for(
                self._submit_and_wait(operation), timeout=self._click_timeout_s
            )
        except asyncio.TimeoutError as exc:
            self._raise_timeout(exc, what, self._click_timeout_s)
        except Exception as exc:  # noqa: BLE001 -- se reclasifica, no se traga
            _raise_reclassified(exc, what)

    async def _submit_and_wait(self, operation: Callable[[], _T]) -> _T:
        loop = asyncio.get_running_loop()
        await self._click_slots.acquire()
        try:
            await self._slots.acquire()
        except BaseException:
            self._click_slots.release()
            raise
        # Entre aquí y `add_done_callback` no hay `await`: una cancelación no
        # puede dejar los permisos sin dueño.
        try:
            future = self._executor.submit(operation)
        except BaseException:
            self._slots.release()
            self._click_slots.release()
            raise

        def release_permits(_done: Any) -> None:
            # Corre en el hilo del worker: `Semaphore.release` no es seguro
            # desde ahí. Si el bucle ya se cerró (apagado), no hay a quién soltar.
            try:
                loop.call_soon_threadsafe(self._slots.release)
                loop.call_soon_threadsafe(self._click_slots.release)
            except RuntimeError:
                logger.debug("bucle cerrado: permisos del cupo sin soltar")

        future.add_done_callback(release_permits)
        return await asyncio.shield(asyncio.wrap_future(future, loop=loop))

    @staticmethod
    def _raise_timeout(exc: BaseException, what: str, timeout_s: float) -> NoReturn:
        logger.warning("el proveedor no contestó en %ss (%s)", timeout_s, what)
        raise UpstreamUnavailable(
            f"YouTube Music no contestó a tiempo ({what})."
        ) from exc

    async def aclose(self) -> None:
        """Cierra el executor propio. Idempotente."""
        self._executor.shutdown(wait=False, cancel_futures=True)


@contextmanager
def _translation_errors_contained(what: str) -> Iterator[None]:
    """Ninguna excepción de la traducción sale de aquí sin ser `ProviderError`.

    `_call` ya reclasifica los fallos de la **llamada**. Esto cubre la
    **traducción**, que es donde la auditoría de M11 encontró la fuga: un
    `"duration": "²:30"` hacía que `int()` lanzara un `ValueError` crudo que
    cruzaba la frontera, y el resolvedor solo captura `ProviderError` -- así que
    no acababa en `TRANSIENT_FAILURE` sino en excepción sin manejar, sin
    expediente y sin reintento posible.

    Ese caso concreto ya está arreglado en `_optional_int`. Esto cierra la
    **clase**: el traductor lee una estructura que nadie controla, y el próximo
    campo que lo sorprenda se escaparía igual. La frontera promete algo
    incondicional (ADR-0002 §2.1: *ninguna excepción del proveedor cruza esta
    frontera*), así que lo que la sostiene también tiene que serlo.

    Se traduce a `UpstreamChanged` y no a `UpstreamUnavailable` porque una
    respuesta que el traductor no entiende es una rotura que hay que arreglar,
    no algo que un reintento vaya a resolver.
    """
    try:
        yield
    except ProviderError:
        raise
    except Exception as exc:  # noqa: BLE001 -- se reclasifica, no se traga
        logger.warning(
            "respuesta de %s no traducible: %s", what, type(exc).__name__
        )
        raise UpstreamChanged(
            f"La respuesta de {what} no se pudo traducir ({type(exc).__name__})."
        ) from exc


def _rows(raw: Any, *, what: str) -> tuple[dict[str, Any], ...]:
    """Las filas utilizables de una respuesta, o `UpstreamChanged` si no lo es.

    Una lista con elementos que no son objetos se tolera saltándolos; lo que no
    se tolera es que la respuesta entera no sea una lista, porque entonces no se
    está leyendo lo que se cree.
    """
    if raw is None:
        return ()
    if not isinstance(raw, (list, tuple)):
        raise UpstreamChanged(f"{what} devolvió {type(raw).__name__} en vez de una lista.")
    # El `limit` que se pide es una petición, no un límite aplicado: nada obliga
    # al proveedor a respetarlo. El tope se aplica **aquí**, antes de traducir,
    # porque cada fila traducida después pasa por un analizador de títulos que
    # corre en el bucle de eventos (M11-2).
    rows = tuple(row for row in raw if isinstance(row, dict))
    if len(rows) > _MAX_ROWS:
        logger.warning(
            "%s devolvió %d filas; se recortan a %d", what, len(rows), _MAX_ROWS
        )
    return rows[:_MAX_ROWS]


def _track_from_row(
    row: dict[str, Any], *, fallback_artists: tuple[ArtistRef, ...] = ()
) -> CandidateTrack | None:
    """Un candidato, o `None` si la fila no sirve como tal.

    Devolver `None` y no lanzar: una fila rota entre veinte buenas es ruido del
    proveedor, no una rotura del contrato.
    """
    video_id = _video_id(row.get("videoId"))
    if video_id is None:
        return None
    title = _text(row.get("title"))
    if not title:
        return None

    artists = _artists_from(row.get("artists")) or fallback_artists
    return CandidateTrack(
        video_id=video_id,
        title=title,
        artists=artists,
        album_title=_album_title(row.get("album")),
        duration_s=_duration_s(row),
        explicit=_optional_bool(row.get("isExplicit")),
        available=_optional_bool(row.get("isAvailable")),
        video_type=_text(row.get("videoType")),
        track_number=_optional_int(row.get("trackNumber")),
        images=_images_from(row.get("thumbnails")),
    )


def _audio_playlist_id(value: Any) -> str | None:
    """El `audioPlaylistId` si tiene la forma esperada; si no, `None` (no es un error)."""
    if isinstance(value, str) and _AUDIO_PLAYLIST_ID_PATTERN.fullmatch(value):
        return value
    return None


def _dig(raw: Any, *path: str | int) -> Any:
    """Baja por `path`; `None` si cualquier paso no existe o no tiene la forma."""
    current = raw
    for step in path:
        if isinstance(step, int):
            if not isinstance(current, list) or step >= len(current):
                return None
            current = current[step]
        else:
            if not isinstance(current, dict):
                return None
            current = current.get(step)
    return current


def _genre_song_rows(raw: Any) -> tuple[dict[str, Any], ...]:
    """Las filas del estante de **canciones** de una página de género.

    El estante se identifica por su **estructura**, no por su cabecera: es el
    carrusel cuyos elementos son `musicResponsiveListItemRenderer` (filas de
    lista). Los demás estantes son `musicTwoRowItemRenderer` (tarjetas), tanto
    las listas como los vídeos musicales. La cabecera («Canciones») es la
    etiqueta del idioma del adaptador y no se lee.

    Medido (2026-10-15, es/ES, en/US, de/DE, fr/FR; Rock, Metal y Clásica):
    cinco estantes, de los que exactamente uno es de filas de lista.
    """
    sections = _dig(
        raw,
        "contents", "singleColumnBrowseResultsRenderer", "tabs", 0, "tabRenderer",
        "content", "sectionListRenderer", "contents",
    )
    if not isinstance(sections, list):
        raise UpstreamChanged("La página de género no tiene la lista de estantes.")
    for section in sections[:_MAX_ROWS]:
        contents = _dig(section, "musicCarouselShelfRenderer", "contents")
        if not isinstance(contents, list):
            continue
        renderers = [
            item["musicResponsiveListItemRenderer"]
            for item in contents
            if isinstance(item, dict)
            and isinstance(item.get("musicResponsiveListItemRenderer"), dict)
        ]
        if renderers:
            return _rows(renderers, what="get_genre_tracks")
    raise UpstreamChanged("La página de género no tiene estante de canciones.")


def _genre_track_from_row(row: dict[str, Any]) -> CandidateTrack | None:
    """Una canción de la página de género. Sin duración: la página no la trae."""
    title_run = _dig(
        row, "flexColumns", 0, "musicResponsiveListItemFlexColumnRenderer", "text", "runs", 0
    )
    watch = _dig(title_run, "navigationEndpoint", "watchEndpoint")
    # Sobre la cadena **cruda**, no por `_video_id`: ese pasa antes por `_text`,
    # que quita los saltos de línea, de modo que `"abc...\n"` se aceptaría
    # saneado. Aquí un identificador con basura se rechaza, no se arregla.
    video_id = _dig(watch, "videoId")
    title = _text(_dig(title_run, "text"))
    if not isinstance(video_id, str) or not _VIDEO_ID_PATTERN.fullmatch(video_id) or not title:
        return None
    video_type = _text(
        _dig(
            watch, "watchEndpointMusicSupportedConfigs", "watchEndpointMusicConfig",
            "musicVideoType",
        )
    )
    return CandidateTrack(
        video_id=video_id,
        title=title,
        artists=_genre_artists(_genre_runs(row, 1)),
        album_title=_genre_album(_genre_runs(row, 2)),
        video_type=video_type,
        images=_images_from(
            _dig(row, "thumbnail", "musicThumbnailRenderer", "thumbnail", "thumbnails")
        ),
    )


def _genre_runs(row: dict[str, Any], column: int) -> list[Any]:
    runs = _dig(
        row, "flexColumns", column, "musicResponsiveListItemFlexColumnRenderer", "text", "runs"
    )
    return runs[:_MAX_ROWS] if isinstance(runs, list) else []


def _genre_page_type(run: Any) -> Any:
    return _dig(
        run, "navigationEndpoint", "browseEndpoint", "browseEndpointContextSupportedConfigs",
        "browseEndpointContextMusicConfig", "pageType",
    )


def _genre_artists(runs: list[Any]) -> tuple[ArtistRef, ...]:
    """Solo los tramos que enlazan a un artista: el resto es separador o «516 M de visualizaciones»."""
    artists: list[ArtistRef] = []
    for run in runs:
        name = _text(_dig(run, "text"))
        if name and _genre_page_type(run) == "MUSIC_PAGE_TYPE_ARTIST":
            artists.append(
                ArtistRef(
                    name=name,
                    provider_id=_text(_dig(run, "navigationEndpoint", "browseEndpoint", "browseId")),
                )
            )
    return tuple(artists)


def _genre_album(runs: list[Any]) -> str | None:
    for run in runs:
        if _genre_page_type(run) == "MUSIC_PAGE_TYPE_ALBUM":
            return _text(_dig(run, "text"))
    return None


def is_artist_browse_id(value: str) -> bool:
    """Para la frontera HTTP (M7 S22): la misma regla que `get_artist`."""
    return _ARTIST_BROWSE_ID_PATTERN.fullmatch(value) is not None


def _require_browse_id(browse_id: Any, pattern: re.Pattern[str]) -> None:
    """Lanza `UpstreamChanged` si no es una cadena con la forma esperada. Sin E/S."""
    if not isinstance(browse_id, str) or not pattern.fullmatch(browse_id):
        length = len(browse_id) if isinstance(browse_id, str) else 0
        raise UpstreamChanged(f"browse_id con formato inesperado ({length} caracteres).")


def _section_rows(raw: dict[str, Any], key: str) -> tuple[dict[str, Any], ...]:
    """Las filas de `raw[key]["results"]`; vacío si el estante falta o no tiene la forma."""
    section = raw.get(key)
    if not isinstance(section, dict):
        return ()
    return _rows(section.get("results"), what=f"get_artist.{key}")


def _album_refs(
    rows: tuple[dict[str, Any], ...], *, fallback_artist: str
) -> tuple[AlbumRef, ...]:
    refs: list[AlbumRef] = []
    for row in rows:
        ref = _album_ref_from_row(row)
        if ref is None or not ALBUM_BROWSE_ID_PATTERN.fullmatch(ref.browse_id):
            continue
        refs.append(ref if ref.artists else replace(ref, artists=(fallback_artist,)))
    return tuple(refs)


def _related_artist_from_row(row: dict[str, Any]) -> ExternalArtistRef | None:
    """Un artista relacionado: el nombre viene en `title`, no en `artist`."""
    browse_id = _text(row.get("browseId"))
    name = _text(row.get("title"))
    if browse_id is None or not _ARTIST_BROWSE_ID_PATTERN.fullmatch(browse_id) or not name:
        return None
    return ExternalArtistRef(
        browse_id=browse_id, name=name, images=_images_from(row.get("thumbnails"))
    )


def _images_from(raw: Any) -> tuple[ImageRef, ...]:
    """Las miniaturas del proveedor que el normalizador acepta (m27 §1.1).

    Lo que no es una lista de objetos con `url`, o cuya URL el normalizador
    rechaza, se descarta sin error: una imagen mala no tumba la página.
    """
    if not isinstance(raw, list):
        return ()
    images: list[ImageRef] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        url = item.get("url")
        if not isinstance(url, str) or strip_size_suffix(url) is None:
            continue
        images.append(
            ImageRef(url=url, width=_dimension(item.get("width")), height=_dimension(item.get("height")))
        )
    return tuple(images)


def _dimension(raw: Any) -> int | None:
    return raw if isinstance(raw, int) and not isinstance(raw, bool) and raw > 0 else None


def _album_ref_from_row(row: dict[str, Any]) -> AlbumRef | None:
    browse_id = _text(row.get("browseId"))
    title = _text(row.get("title"))
    if not browse_id or not title:
        return None
    return AlbumRef(
        browse_id=browse_id,
        title=title,
        # De `artists[]`. Aquí se leía `artist`, en singular, y **ese campo no
        # existe**: una fila de la búsqueda de álbumes trae `artists`,
        # `browseId`, `category`, `duration`, `isExplicit`, `playlistId`,
        # `resultType`, `thumbnails`, `title`, `type` y `year`. El singular sí
        # existe en la búsqueda de *artistas*, que es de donde salió la
        # confusión.
        #
        # Así que `AlbumRef.artists` llegaba vacío, y con él la etapa E quedaba
        # apagada desde M11: la verificación de D-108 descarta el álbum cuando
        # no hay artista, de modo que **no aceptaba ninguno**. La única vía que
        # seguía pasando era la del objetivo sin artistas, que es el caso que
        # D-108 quería cerrar.
        artists=_artist_names_from(row.get("artists")),
        year=_year(row.get("year")),
        images=_images_from(row.get("thumbnails")),
    )


def _external_artist_from_row(row: dict[str, Any]) -> ExternalArtistRef | None:
    """Una fila de la búsqueda de artistas, o `None` si no sirve.

    El nombre está en `artist` (singular), que en esta búsqueda sí existe. Sin
    `browseId` de forma válida o sin nombre se descarta: el cliente abriría una
    página con un identificador que luego se pasa al upstream.
    """
    browse_id = _text(row.get("browseId"))
    if browse_id is None or not _ARTIST_BROWSE_ID_PATTERN.fullmatch(browse_id):
        return None
    name = _text(row.get("artist"))
    if not name:
        return None
    return ExternalArtistRef(
        browse_id=browse_id, name=name, images=_images_from(row.get("thumbnails"))
    )


def _artist_names_from(raw: Any) -> tuple[str, ...]:
    """Los nombres de `artists[]`, sin los ids que aquí nadie lee."""
    return tuple(artist.name for artist in _artists_from(raw))


def _artists_from(raw: Any) -> tuple[ArtistRef, ...]:
    if not isinstance(raw, (list, tuple)):
        return ()
    artists: list[ArtistRef] = []
    for entry in raw:
        if isinstance(entry, dict):
            name = _text(entry.get("name"))
            if name:
                artists.append(ArtistRef(name=name, provider_id=_text(entry.get("id"))))
        elif (name := _text(entry)) is not None:
            # Algunas respuestas dan los artistas como cadenas sueltas.
            artists.append(ArtistRef(name=name))
    return tuple(artists)


def _album_title(raw: Any) -> str | None:
    if isinstance(raw, dict):
        return _text(raw.get("name")) or _text(raw.get("title"))
    return _text(raw)


def _duration_s(row: dict[str, Any]) -> int | None:
    """Segundos, prefiriendo el entero y cayendo al texto `m:ss`.

    Un `0` se devuelve como `None`: YouTube Music usa el cero para «no lo sé», y
    tratarlo como una duración real es el error que §13.1 corrige -- una pista
    de duración desconocida no puede alcanzar banda Alta, y para eso hay que
    poder distinguirla de una de cero segundos, que no existe.
    """
    seconds = _optional_int(row.get("duration_seconds"))
    if seconds is None:
        seconds = _parse_clock(row.get("duration"))
    if seconds is None or seconds <= 0:
        return None
    return seconds


def _parse_clock(raw: Any) -> int | None:
    """`"3:45"` o `"1:02:03"` a segundos. `None` si no se puede leer."""
    text = _text(raw)
    if not text:
        return None
    parts = text.split(":")
    if not 1 <= len(parts) <= 3:
        return None
    seconds = 0
    for part in parts:
        value = _optional_int(part)
        if value is None or value < 0:
            return None
        seconds = seconds * 60 + value
    return seconds


def _video_id(raw: Any) -> str | None:
    """Once caracteres del alfabeto de YouTube, o nada.

    Longitud **exacta** y alfabeto cerrado. Aceptar cualquier cosa larga
    trasladaba el fallo a la escritura, donde aborta la transacción que el
    expediente comparte con la operación del usuario (M11-2).
    """
    text = _text(raw)
    if text is None or not _VIDEO_ID_PATTERN.fullmatch(text):
        return None
    return text


def normalize_artist_description(raw: Any) -> str | None:
    """Texto plano de la descripción del artista, o `None` (m10-v2-design §C.1).

    Quita caracteres de control salvo el salto de línea, colapsa espacios y
    tabuladores, conserva los saltos de párrafo (3 o más saltos pasan a 2),
    recorta los extremos y acota a 2000 caracteres cortando en límite de palabra
    con una elipsis. No interpreta HTML ni markdown: es texto de terceros que el
    cliente pinta tal cual.
    """
    if not isinstance(raw, str):
        return None
    unified = raw[:_MAX_RAW_DESCRIPTION_LENGTH].replace("\r\n", "\n").replace("\r", "\n")
    kept = "".join(ch for ch in unified if ch == "\n" or unicodedata.category(ch)[0] != "C")
    text = _INLINE_WHITESPACE.sub(" ", kept)
    text = _SPACES_AROUND_NEWLINE.sub("\n", text)
    text = _PARAGRAPH_RUN.sub("\n\n", text).strip()
    if len(text) > _MAX_DESCRIPTION_LENGTH:
        room = _MAX_DESCRIPTION_LENGTH - len(_DESCRIPTION_ELLIPSIS)
        head = text[:room]
        if not text[room].isspace():
            cut = max(head.rfind(" "), head.rfind("\n"))
            head = head[:cut] if cut > 0 else head
        text = head.rstrip() + _DESCRIPTION_ELLIPSIS
    return text or None


def _text(raw: Any) -> str | None:
    """Texto utilizable: sin caracteres de control y acotado.

    Los caracteres de control se eliminan porque un `NUL` aborta la escritura
    en PostgreSQL (`22021`) y una secuencia de escape ANSI o un salto de línea
    permiten **fabricar líneas de log falsas** desde el título de un vídeo. El
    truncado acota el coste del análisis, que corre en el bucle de eventos.
    """
    if not isinstance(raw, str):
        return None
    cleaned = "".join(
        ch for ch in raw[: _MAX_TEXT_LENGTH * 2] if unicodedata.category(ch)[0] != "C"
    )
    stripped = cleaned.strip()[:_MAX_TEXT_LENGTH]
    return stripped or None


def _optional_int(raw: Any) -> int | None:
    """Un entero, o nada. **Nunca lanza** (M11-1).

    `str.isdigit()` es `True` para caracteres que `int()` rechaza -- superíndices
    como `"²"`, fracciones --, así que `isdigit()` seguido de `int()` lanzaba un
    `ValueError` crudo que cruzaba la frontera del proveedor y rompía la
    invariante 3: el resolvedor solo captura `ProviderError`, de modo que el
    fallo no acababa en `TRANSIENT_FAILURE` sino en excepción sin manejar, sin
    expediente y sin posibilidad de reintento.

    `isascii() and isdecimal()` acota al alfabeto que `int()` sí acepta, y el
    tope de longitud evita el aborto de `int()` por encima de 4300 dígitos.
    """
    if isinstance(raw, bool):
        return None
    if isinstance(raw, int):
        return raw
    if not isinstance(raw, str):
        return None
    stripped = raw.strip()
    if not stripped.isascii() or not stripped.isdecimal():
        return None
    if len(stripped) > _MAX_DIGITS:
        return None
    return int(stripped)


def _optional_bool(raw: Any) -> bool | None:
    """`None` cuando el proveedor no se pronunció.

    Importa para `isAvailable`: solo un `False` explícito descarta un candidato
    (D-108). Si se tratara la ausencia como `False`, la etapa E se quedaría sin
    candidatos en cuanto el proveedor dejara de mandar el campo.
    """
    if isinstance(raw, bool):
        return raw
    if isinstance(raw, str):
        lowered = raw.strip().lower()
        if lowered in _FALSE_STRINGS:
            return False
        if lowered in {"true", "1", "yes"}:
            return True
    return None


def _year(raw: Any) -> int | None:
    value = _optional_int(raw)
    if value is None or not 1000 <= value <= 9999:
        return None
    return value
