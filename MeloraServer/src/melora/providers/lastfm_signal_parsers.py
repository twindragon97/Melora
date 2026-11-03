"""Parsers puros de las lecturas de Last.fm de M23a (spec m23a-signals §5.3, DM-7, DM-10, DM-19, DM-20).

Reciben el `dict` que devuelve `LastFmClient.read`; no llaman a la red ni a la base.

Tres reglas mandan sobre el resto:

- **Vacío no es malformado (DM-7).** Sólo una clave contenedora presente, sin elementos, es «vacío». Una
  respuesta sin la clave contenedora, o de tipo inesperado, lanza `LastFmReadError(MALFORMED)`, para que
  una respuesta rara nunca borre datos del usuario.
- **Se descarta la fila, no la respuesta.** Una fila sin nombre, con `match` fuera de 0..1, con un número no
  numérico o fuera de `int4`, o con un nombre hostil (NUL, surrogate suelto, demasiado largo) se cuenta en
  `dropped` y se omite. Ninguna fila rompe el parser: sólo `LastFmReadError` sale de aquí.
- **Sin datos útiles no es vacío (CF1).** Si todas las filas se descartaron, o `total > 0` y no hay filas
  (salvo una página pedida más allá del final), la respuesta es `MALFORMED`. Las filas `nowplaying` no
  cuentan como descartadas. El parser es puro: `dropped` lo registra el lector.

`mbid`, imágenes y URL no se leen (DM-10). La identidad es `normalize_name` / `normalize_title`.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from melora.catalog.normalization import normalize_name, normalize_title
from melora.providers.lastfm_client import LastFmReadError, LastFmReadErrorKind

#: Etiquetas que se guardan por artista `[MEDIDO R4]`; `artist.getTopTags` ignora `limit`.
TOP_TAGS_KEPT = 10

#: Tope de un nombre o título; un valor mayor es basura u hostil.
MAX_NAME_CHARS = 512
#: Tope en bytes de una clave normalizada: dos claves más el resto de la clave primaria deben caber en un
#: índice btree (~2,7 KB). La normalización puede ensanchar el texto, así que limitar el nombre no basta.
MAX_KEY_BYTES = 1200
#: Las columnas `playcount`, `weight` y `observed_total` son int4.
INT4_MAX = 2**31 - 1
#: Más cifras que esto no caben en int4; se rechaza antes de convertir (`int()` tiene un límite de 4300).
_MAX_DIGITS = 10

_TEXT = "#text"


@dataclass(frozen=True, slots=True)
class TopArtistRow:
    artist_name: str
    artist_key: str
    playcount: int
    rank: int | None


@dataclass(frozen=True, slots=True)
class TrackRow:
    """Fila de `getTopTracks` (con `playcount` y `rank`) o de `getLovedTracks` (con `event_at`, opcional)."""

    artist_name: str
    artist_key: str
    title: str
    title_key: str
    playcount: int | None
    rank: int | None
    event_at: datetime | None


@dataclass(frozen=True, slots=True)
class RecentTrackRow:
    artist_name: str
    artist_key: str
    title: str
    title_key: str
    event_at: datetime


@dataclass(frozen=True, slots=True)
class SimilarArtistRow:
    similar_name: str
    similar_key: str
    match: float


@dataclass(frozen=True, slots=True)
class TagRow:
    tag_name: str
    tag_key: str
    weight: int


@dataclass(frozen=True, slots=True)
class UserPage[Row]:
    """`rows` vacío con la clave presente es «vacío». `total` y `total_pages` son `None` si el `@attr` no los trae."""

    rows: tuple[Row, ...]
    total: int | None
    total_pages: int | None
    dropped: int


@dataclass(frozen=True, slots=True)
class ArtistPage[Row]:
    """`queried_artist` es `@attr.artist`: el nombre corregido por `autocorrect=1` (DM-19)."""

    rows: tuple[Row, ...]
    queried_artist: str | None
    dropped: int
    #: Sólo `artist.getTopTracks` sin `@attr.artist`: el artista de cada fila, para la guarda DM-31.
    row_artist_names: tuple[str, ...] = ()


def parse_top_artists(body: Any) -> UserPage[TopArtistRow]:
    method = "user.getTopArtists"
    container = _container(body, "topartists", method)

    def build(item: dict[str, Any]) -> TopArtistRow | None:
        name = _text(item.get("name"))
        playcount = _count(item.get("playcount"))
        key = _key(name, normalize_name)
        if name is None or key is None or playcount is None:
            return None
        return TopArtistRow(name, key, playcount, _rank(item))

    return _user_page(container, "artist", method, build)


def parse_top_tracks(body: Any) -> UserPage[TrackRow]:
    method = "user.getTopTracks"
    container = _container(body, "toptracks", method)

    def build(item: dict[str, Any]) -> TrackRow | None:
        artist = _artist_name(item.get("artist"))
        title = _text(item.get("name"))
        playcount = _count(item.get("playcount"))
        artist_key = _key(artist, normalize_name)
        title_key = _key(title, normalize_title)
        if artist is None or title is None or artist_key is None or title_key is None or playcount is None:
            return None
        return TrackRow(artist, artist_key, title, title_key, playcount, _rank(item), None)

    return _user_page(container, "track", method, build)


def parse_recent_tracks(body: Any) -> UserPage[RecentTrackRow]:
    """Omite la pista que suena (`@attr.nowplaying`, sin contarla) y descarta las filas sin fecha `[NO MEDIDO]`."""
    method = "user.getRecentTracks"
    container = _container(body, "recenttracks", method)

    def build(item: dict[str, Any]) -> RecentTrackRow | None:
        artist = _artist_name(item.get("artist"))
        title = _text(item.get("name"))
        event_at = _event_at(item.get("date"))
        artist_key = _key(artist, normalize_name)
        title_key = _key(title, normalize_title)
        if artist is None or title is None or artist_key is None or title_key is None or event_at is None:
            return None
        return RecentTrackRow(artist, artist_key, title, title_key, event_at)

    return _user_page(container, "track", method, build, ignore=_is_now_playing)


def parse_loved_tracks(body: Any) -> UserPage[TrackRow]:
    """La fecha no es obligatoria (§5.3 sólo la pide en `recent`): sin ella `event_at` es `None`."""
    method = "user.getLovedTracks"
    container = _container(body, "lovedtracks", method)

    def build(item: dict[str, Any]) -> TrackRow | None:
        artist = _artist_name(item.get("artist"))
        title = _text(item.get("name"))
        artist_key = _key(artist, normalize_name)
        title_key = _key(title, normalize_title)
        if artist is None or title is None or artist_key is None or title_key is None:
            return None
        return TrackRow(artist, artist_key, title, title_key, None, None, _event_at(item.get("date")))

    return _user_page(container, "track", method, build)


def parse_similar_artists(body: Any) -> ArtistPage[SimilarArtistRow]:
    method = "artist.getSimilar"
    container = _container(body, "similarartists", method)

    def build(item: dict[str, Any]) -> SimilarArtistRow | None:
        name = _text(item.get("name"))
        match = _unit_interval(item.get("match"))
        key = _key(name, normalize_name)
        if name is None or key is None or match is None:
            return None
        return SimilarArtistRow(name, key, match)

    rows, dropped, _ = _rows(container, "artist", method, build)
    return ArtistPage(rows, _queried_artist(container), dropped)


def parse_top_tags(body: Any) -> ArtistPage[TagRow]:
    method = "artist.getTopTags"
    container = _container(body, "toptags", method)

    def build(item: dict[str, Any]) -> TagRow | None:
        name = _text(item.get("name"))
        weight = _count(item.get("count"))
        key = _key(name, normalize_name)
        if name is None or key is None or weight is None:
            return None
        return TagRow(name, key, weight)

    rows, dropped, _ = _rows(container, "tag", method, build)
    return ArtistPage(rows[:TOP_TAGS_KEPT], _queried_artist(container), dropped)


#: Una pista de más de 24 h es basura de Last.fm, no una duración: cuenta como desconocida.
MAX_TRACK_DURATION_SECONDS = 24 * 60 * 60
#: Lo que, tras redondear a segundos, aún cabe en el tope (medio segundo de margen).
_MAX_TRACK_DURATION_MILLISECONDS = MAX_TRACK_DURATION_SECONDS * 1000 + 500


def parse_track_duration(body: Any) -> int | None:
    """Duración en segundos de `track.getInfo` (DM-62), o `None` si Last.fm no la sabe.

    `duration` llega en milisegundos y como texto. Falta, vacía, `"0"`, no numérica, negativa o absurda
    (más de 24 h, o fuera de `int4`) es `None`: «Last.fm no sabe la duración» no es un fallo. Sólo una
    respuesta sin la clave `track`, o de tipo inesperado, es `MALFORMED`.

    El error 6 (pista desconocida) no llega aquí: `LastFmClient.read` lo lanza como `UNKNOWN_ENTITY` y lo
    trata quien llama, con el mismo significado que `None`.
    """
    track = _container(body, "track", "track.getInfo")
    raw = track.get("duration")
    if isinstance(raw, bool) or not isinstance(raw, str | int):
        return None
    if isinstance(raw, str):
        raw = raw.strip()
        if not raw.isascii() or not raw.isdigit() or len(raw) > _MAX_DIGITS:
            return None
    milliseconds = int(raw)
    # Se compara antes de dividir: `int / 1000` lanza `OverflowError` con un entero JSON de 309+ dígitos.
    if milliseconds <= 0 or milliseconds > _MAX_TRACK_DURATION_MILLISECONDS:
        return None
    seconds = round(milliseconds / 1000)
    if seconds <= 0 or seconds > MAX_TRACK_DURATION_SECONDS or seconds > INT4_MAX:
        return None
    return seconds


@dataclass(frozen=True, slots=True)
class ArtistTopTrackRow:
    title: str
    title_key: str
    rank: int


@dataclass(frozen=True, slots=True)
class TagTopTrackRow:
    artist_name: str
    artist_key: str
    title: str
    title_key: str
    rank: int
    duration_s: int | None


@dataclass(frozen=True, slots=True)
class TagPage[Row]:
    """`queried_tag` es `@attr.tag` de la respuesta."""

    rows: tuple[Row, ...]
    queried_tag: str | None
    dropped: int


#: Tope de la duración de una fila de `tag.getTopTracks`.
MAX_TAG_TRACK_DURATION_SECONDS = 3600


def parse_artist_top_tracks(body: Any) -> ArtistPage[ArtistTopTrackRow]:
    """`artist.getTopTracks` (DM-34): título y `rank` > 0; sin `rank` válido la fila se descarta.

    Si la respuesta no trae `@attr.artist`, los `artist.name` de las filas se devuelven en `row_artist_names`
    para que quien llama los contraste con el artista pedido (DM-31). Con `@attr.artist` no hacen falta.
    """
    method = "artist.getTopTracks"
    container = _container(body, "toptracks", method)
    queried = _queried_artist(container)
    row_artist_names: list[str] = []

    def build(item: dict[str, Any]) -> ArtistTopTrackRow | None:
        if queried is None:
            artist = item.get("artist")
            name = _text(artist.get("name") if isinstance(artist, dict) else artist)
            if name is not None:
                row_artist_names.append(name)
        title = _text(item.get("name"))
        title_key = _key(title, normalize_title)
        rank = _rank(item)
        if title is None or title_key is None or not rank:
            return None
        return ArtistTopTrackRow(title, title_key, rank)

    rows, dropped, _ = _rows(container, "track", method, build)
    return ArtistPage(rows, queried, dropped, tuple(row_artist_names))


def parse_tag_top_tracks(body: Any) -> TagPage[TagTopTrackRow]:
    """`tag.getTopTracks` (DM-64): artista, título, `rank` > 0 y duración opcional."""
    method = "tag.getTopTracks"
    container = _container(body, "tracks", method)

    def build(item: dict[str, Any]) -> TagTopTrackRow | None:
        artist = _artist_name(item.get("artist"))
        title = _text(item.get("name"))
        artist_key = _key(artist, normalize_name)
        title_key = _key(title, normalize_title)
        rank = _rank(item)
        if artist is None or title is None or artist_key is None or title_key is None or not rank:
            return None
        return TagTopTrackRow(artist, artist_key, title, title_key, rank, _tag_duration_seconds(item.get("duration")))

    rows, dropped, _ = _rows(container, "track", method, build)
    attr = container.get("@attr")
    queried_tag = _text(attr.get("tag")) if isinstance(attr, dict) else None
    return TagPage(rows, queried_tag, dropped)


def _tag_duration_seconds(raw: Any) -> int | None:
    """La unidad de `duration` en `tag.getTopTracks` no está medida; se trata como segundos.

    Si en realidad fueran milisegundos, toda duración real (más de 60 000) supera el tope y cae a `None`,
    y la pista se pide por `track.getInfo`: un fallo seguro. Cero, vacía o no numérica también es `None`.
    """
    seconds = _count(raw)
    if not seconds or seconds > MAX_TAG_TRACK_DURATION_SECONDS:
        return None
    return seconds


def _malformed(method: str) -> LastFmReadError:
    return LastFmReadError(LastFmReadErrorKind.MALFORMED, method)


def _container(body: Any, key: str, method: str) -> dict[str, Any]:
    if not isinstance(body, dict):
        raise _malformed(method)
    container = body.get(key)
    if not isinstance(container, dict):
        raise _malformed(method)
    return container


def _rows[Row](
    container: dict[str, Any],
    item_key: str,
    method: str,
    build: Callable[[dict[str, Any]], Row | None],
    ignore: Callable[[dict[str, Any]], bool] | None = None,
) -> tuple[tuple[Row, ...], int, int]:
    """Devuelve `(filas, descartadas, ignoradas)`.

    Lista, objeto suelto o ausencia (vacío). Cualquier otro tipo es malformado, y también lo es que todo lo
    que había se descartara: una respuesta sin datos útiles no es «vacía». Las ignoradas no cuentan como
    descartadas, pero sí como prueba de que la respuesta tenía contenido.
    """
    if item_key not in container:
        return (), 0, 0
    raw = container[item_key]
    items = [raw] if isinstance(raw, dict) else raw
    if not isinstance(items, list) or not all(isinstance(item, dict) for item in items):
        raise _malformed(method)
    rows: list[Row] = []
    dropped = 0
    ignored = 0
    for item in items:
        if ignore is not None and ignore(item):
            ignored += 1
            continue
        try:
            row = build(item)
        except (ValueError, OverflowError):  # una fila hostil se descarta, nunca rompe
            row = None
        if row is None:
            dropped += 1
        else:
            rows.append(row)
    if not rows and dropped:
        raise _malformed(method)
    return tuple(rows), dropped, ignored


def _user_page[Row](
    container: dict[str, Any],
    item_key: str,
    method: str,
    build: Callable[[dict[str, Any]], Row | None],
    ignore: Callable[[dict[str, Any]], bool] | None = None,
) -> UserPage[Row]:
    rows, dropped, ignored = _rows(container, item_key, method, build, ignore)
    attr = container.get("@attr")
    if attr is None:
        return UserPage(rows, None, None, dropped)
    if not isinstance(attr, dict):
        raise _malformed(method)
    total = _count(attr.get("total"))
    total_pages = _count(attr.get("totalPages"))
    if ("total" in attr and total is None) or ("totalPages" in attr and total_pages is None):
        raise _malformed(method)
    if total and total_pages == 0:  # se contradice: hay elementos pero ninguna página
        raise _malformed(method)
    page = _count(attr.get("page"))
    is_past_end = page is not None and total_pages is not None and page > total_pages
    if not rows and not ignored and total and not is_past_end:
        raise _malformed(method)
    return UserPage(rows, total, total_pages, dropped)


def _queried_artist(container: dict[str, Any]) -> str | None:
    attr = container.get("@attr")
    return _text(attr.get("artist")) if isinstance(attr, dict) else None


def _is_now_playing(item: dict[str, Any]) -> bool:
    attr = item.get("@attr")
    return isinstance(attr, dict) and attr.get("nowplaying") not in (None, "", "false", False)


def _text(value: Any) -> str | None:
    """Texto no vacío y sano: sin NUL (Postgres no lo guarda), sin surrogates sueltos y de a lo sumo `MAX_NAME_CHARS`."""
    if not isinstance(value, str) or len(value) > MAX_NAME_CHARS:
        return None
    stripped = value.strip()
    if not stripped or "\x00" in stripped:
        return None
    try:
        stripped.encode("utf-8")
    except UnicodeEncodeError:
        return None
    return stripped


def _key(text: str | None, normalize: Callable[[str], str]) -> str | None:
    """Clave normalizada que cabe en el índice; `None` si no hay texto o la clave es demasiado larga."""
    if text is None:
        return None
    key = normalize(text)
    return key if len(key.encode("utf-8")) <= MAX_KEY_BYTES else None


def _artist_name(value: Any) -> str | None:
    """El artista anidado es `{name}` en unos métodos y `{#text}` en otros `[MEDIDO R8]`."""
    if not isinstance(value, dict):
        return None
    return _text(value.get("name")) or _text(value.get(_TEXT))


def _count(value: Any) -> int | None:
    """Entero de 0 a `INT4_MAX`, como `int` o como cadena decimal."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        number = value
    elif isinstance(value, str) and value.strip().isascii() and value.strip().isdigit():
        digits = value.strip()
        if len(digits) > _MAX_DIGITS:
            return None
        number = int(digits)
    else:
        return None
    return number if 0 <= number <= INT4_MAX else None


def _rank(item: dict[str, Any]) -> int | None:
    attr = item.get("@attr")
    return _count(attr.get("rank")) if isinstance(attr, dict) else None


def _unit_interval(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        number = float(value) if isinstance(value, int | float | str) else None
    except (ValueError, OverflowError):
        return None
    if number is None or not math.isfinite(number) or not 0.0 <= number <= 1.0:
        return None
    return number


def _event_at(date: Any) -> datetime | None:
    if not isinstance(date, dict):
        return None
    uts = _count(date.get("uts"))
    if uts is None:
        return None
    try:
        return datetime.fromtimestamp(uts, UTC)
    except (OverflowError, OSError, ValueError):
        return None
