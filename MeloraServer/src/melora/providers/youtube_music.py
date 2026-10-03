"""Adaptador de YouTube Music: el único sitio donde se sabe qué es `ytmusicapi`.

ADR-0002 §2.1 y §5. Traduce las respuestas de la biblioteca al modelo de
`catalog.py` y sus fallos a los tipos de `errors.py`. Fuera de este módulo,
Melora no sabe que YouTube Music existe.

**Por qué cada llamada va a un hilo.** `ytmusicapi` es síncrona y hace peticiones
HTTP bloqueantes. Llamarla desde una corrutina congelaría el bucle de eventos del
proceso `api` entero -- no solo esta petición: *todas*, incluido el *healthcheck*.
Así que cada llamada va por `asyncio.to_thread`. No es un detalle de estilo: es
la diferencia entre una búsqueda lenta y un servidor caído.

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
from typing import Any, Callable, TypeVar

from melora.providers.catalog import AlbumDetail, AlbumRef, ArtistRef, CandidateTrack
from melora.providers.errors import RateLimited, UpstreamChanged, UpstreamUnavailable

logger = logging.getLogger(__name__)

_T = TypeVar("_T")

#: Longitud de un `videoId` de YouTube. Un valor más corto no es un candidato
#: utilizable, y aceptarlo solo traslada el fallo al momento de descargar.
_VIDEO_ID_LENGTH = 11

#: Textos que YouTube Music usa para marcar un resultado como no disponible en
#: la respuesta cruda. Se comprueba el booleano `isAvailable`; esto es para los
#: casos en que llega como cadena, que `ytmusicapi` no normaliza siempre.
_FALSE_STRINGS = frozenset({"false", "0", "no"})


class YouTubeMusicCatalogProvider:
    """Implementación de `MusicCatalogProvider` sobre `ytmusicapi`.

    El cliente se recibe ya construido en vez de crearse aquí: así una prueba
    puede pasar un doble sin tocar la red, y la construcción real (con su sesión,
    sus cabeceras y su configuración) vive en el arranque, que es donde se
    pueden leer los ajustes.
    """

    def __init__(self, client: Any) -> None:
        self._client = client

    async def search_tracks(self, query: str, *, limit: int) -> tuple[CandidateTrack, ...]:
        raw = await self._call(
            lambda: self._client.search(query, filter="songs", limit=limit),
            what="search_tracks",
        )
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
        return tuple(
            album
            for row in _rows(raw, what="search_albums")
            if (album := _album_ref_from_row(row)) is not None
        )

    async def get_album(self, browse_id: str) -> AlbumDetail | None:
        raw = await self._call(
            lambda: self._client.get_album(browse_id),
            what="get_album",
        )
        if raw is None:
            return None
        if not isinstance(raw, dict):
            raise UpstreamChanged(
                f"get_album devolvió {type(raw).__name__} en vez de un objeto."
            )

        album_artists = _artists_from(raw.get("artists"))
        tracks = tuple(
            candidate
            for row in _rows(raw.get("tracks") or (), what="get_album.tracks")
            # Las pistas de un álbum de un solo artista no repiten el crédito:
            # viene en el álbum. Sin este relevo, verificar el artista en la
            # etapa E (D-108) rechazaría discos enteros por un dato que el
            # proveedor sí da, solo que un nivel más arriba.
            if (candidate := _track_from_row(row, fallback_artists=album_artists)) is not None
        )
        return AlbumDetail(
            browse_id=browse_id,
            title=_text(raw.get("title")) or "",
            artists=album_artists,
            year=_year(raw.get("year")),
            tracks=tracks,
        )

    async def _call(self, operation: Callable[[], _T], *, what: str) -> _T:
        """Ejecuta una llamada bloqueante fuera del bucle y traduce su fallo.

        La traducción es deliberadamente gruesa: `ytmusicapi` no expone una
        jerarquía de excepciones estable, así que se mira el texto. Es frágil, y
        por eso el caso por defecto es `UpstreamUnavailable` -- *transitorio* --
        en vez de `UpstreamChanged`: ante la duda, lo correcto es reintentar, no
        declarar rota la integración. Lo que nunca puede pasar es que un fallo
        salga de aquí como «no hay resultados».
        """
        try:
            return await asyncio.to_thread(operation)
        except Exception as exc:  # noqa: BLE001 -- se reclasifica, no se traga
            message = str(exc).lower()
            if "429" in message or "too many requests" in message or "rate" in message:
                logger.warning("proveedor limitando el ritmo en %s", what)
                raise RateLimited(f"YouTube Music limita el ritmo ({what}).") from exc
            logger.warning(
                "fallo del proveedor en %s: %s", what, type(exc).__name__
            )
            raise UpstreamUnavailable(
                f"No se pudo consultar YouTube Music ({what}): {type(exc).__name__}."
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
    return tuple(row for row in raw if isinstance(row, dict))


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
    )


def _album_ref_from_row(row: dict[str, Any]) -> AlbumRef | None:
    browse_id = _text(row.get("browseId"))
    title = _text(row.get("title"))
    if not browse_id or not title:
        return None
    return AlbumRef(
        browse_id=browse_id,
        title=title,
        # Singular a propósito: la búsqueda de álbumes da `artist`, una cadena,
        # mientras que las pistas dan `artists[]`. Ver `AlbumRef`.
        artist=_text(row.get("artist")),
        year=_year(row.get("year")),
    )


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
    if not all(part.isdigit() for part in parts) or not 1 <= len(parts) <= 3:
        return None
    seconds = 0
    for part in parts:
        seconds = seconds * 60 + int(part)
    return seconds


def _video_id(raw: Any) -> str | None:
    text = _text(raw)
    if text is None or len(text) < _VIDEO_ID_LENGTH:
        return None
    return text


def _text(raw: Any) -> str | None:
    if not isinstance(raw, str):
        return None
    stripped = raw.strip()
    return stripped or None


def _optional_int(raw: Any) -> int | None:
    if isinstance(raw, bool):
        return None
    if isinstance(raw, int):
        return raw
    if isinstance(raw, str) and raw.strip().isdigit():
        return int(raw.strip())
    return None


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
