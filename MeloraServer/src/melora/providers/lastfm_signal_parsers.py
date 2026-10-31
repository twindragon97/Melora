"""Parsers puros de las lecturas de Last.fm de M23a (spec m23a-signals §5.3, DM-7, DM-10, DM-19, DM-20).

Reciben el `dict` que devuelve `LastFmClient.read`; no llaman a la red ni a la base.

Dos reglas mandan sobre el resto:

- **Vacío no es malformado (DM-7).** Sólo una clave contenedora presente, sin elementos, es «vacío». Una
  respuesta sin la clave contenedora, o de tipo inesperado, lanza `LastFmReadError(MALFORMED)`, para que
  una respuesta rara nunca borre datos del usuario.
- **Se descarta la fila, no la respuesta.** Una fila sin nombre, con `match` fuera de 0..1 o con un número
  no numérico se cuenta en `dropped` y se omite.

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

_TEXT = "#text"


@dataclass(frozen=True, slots=True)
class TopArtistRow:
    artist_name: str
    artist_key: str
    playcount: int
    rank: int | None


@dataclass(frozen=True, slots=True)
class TrackRow:
    """Fila de `getTopTracks` (con `playcount` y `rank`) o de `getLovedTracks` (con `event_at`)."""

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


def parse_top_artists(body: Any) -> UserPage[TopArtistRow]:
    method = "user.getTopArtists"
    container = _container(body, "topartists", method)

    def build(item: dict[str, Any]) -> TopArtistRow | None:
        name = _text(item.get("name"))
        playcount = _count(item.get("playcount"))
        if name is None or playcount is None:
            return None
        return TopArtistRow(name, normalize_name(name), playcount, _rank(item))

    return _user_page(container, "artist", method, build)


def parse_top_tracks(body: Any) -> UserPage[TrackRow]:
    method = "user.getTopTracks"
    container = _container(body, "toptracks", method)

    def build(item: dict[str, Any]) -> TrackRow | None:
        artist = _artist_name(item.get("artist"))
        title = _text(item.get("name"))
        playcount = _count(item.get("playcount"))
        if artist is None or title is None or playcount is None:
            return None
        return TrackRow(
            artist, normalize_name(artist), title, normalize_title(title), playcount, _rank(item), None
        )

    return _user_page(container, "track", method, build)


def parse_recent_tracks(body: Any) -> UserPage[RecentTrackRow]:
    """Ignora la pista que suena (`@attr.nowplaying`) y las filas sin fecha `[NO MEDIDO]`, y las cuenta."""
    method = "user.getRecentTracks"
    container = _container(body, "recenttracks", method)

    def build(item: dict[str, Any]) -> RecentTrackRow | None:
        attr = item.get("@attr")
        if isinstance(attr, dict) and attr.get("nowplaying") not in (None, "", "false", False):
            return None
        artist = _artist_name(item.get("artist"))
        title = _text(item.get("name"))
        event_at = _event_at(item.get("date"))
        if artist is None or title is None or event_at is None:
            return None
        return RecentTrackRow(artist, normalize_name(artist), title, normalize_title(title), event_at)

    return _user_page(container, "track", method, build)


def parse_loved_tracks(body: Any) -> UserPage[TrackRow]:
    method = "user.getLovedTracks"
    container = _container(body, "lovedtracks", method)

    def build(item: dict[str, Any]) -> TrackRow | None:
        artist = _artist_name(item.get("artist"))
        title = _text(item.get("name"))
        event_at = _event_at(item.get("date"))
        if artist is None or title is None or event_at is None:
            return None
        return TrackRow(artist, normalize_name(artist), title, normalize_title(title), None, None, event_at)

    return _user_page(container, "track", method, build)


def parse_similar_artists(body: Any) -> ArtistPage[SimilarArtistRow]:
    method = "artist.getSimilar"
    container = _container(body, "similarartists", method)

    def build(item: dict[str, Any]) -> SimilarArtistRow | None:
        name = _text(item.get("name"))
        match = _unit_interval(item.get("match"))
        if name is None or match is None:
            return None
        return SimilarArtistRow(name, normalize_name(name), match)

    rows, dropped = _rows(container, "artist", method, build)
    return ArtistPage(rows, _queried_artist(container), dropped)


def parse_top_tags(body: Any) -> ArtistPage[TagRow]:
    method = "artist.getTopTags"
    container = _container(body, "toptags", method)

    def build(item: dict[str, Any]) -> TagRow | None:
        name = _text(item.get("name"))
        weight = _count(item.get("count"))
        if name is None or weight is None:
            return None
        return TagRow(name, normalize_name(name), weight)

    rows, dropped = _rows(container, "tag", method, build)
    return ArtistPage(rows[:TOP_TAGS_KEPT], _queried_artist(container), dropped)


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
) -> tuple[tuple[Row, ...], int]:
    """Lista, objeto suelto o ausencia (vacío). Cualquier otro tipo es malformado."""
    if item_key not in container:
        return (), 0
    raw = container[item_key]
    items = [raw] if isinstance(raw, dict) else raw
    if not isinstance(items, list) or not all(isinstance(item, dict) for item in items):
        raise _malformed(method)
    rows: list[Row] = []
    dropped = 0
    for item in items:
        row = build(item)
        if row is None:
            dropped += 1
        else:
            rows.append(row)
    return tuple(rows), dropped


def _user_page[Row](
    container: dict[str, Any],
    item_key: str,
    method: str,
    build: Callable[[dict[str, Any]], Row | None],
) -> UserPage[Row]:
    rows, dropped = _rows(container, item_key, method, build)
    attr = container.get("@attr")
    if attr is None:
        return UserPage(rows, None, None, dropped)
    if not isinstance(attr, dict):
        raise _malformed(method)
    total = _count(attr.get("total"))
    total_pages = _count(attr.get("totalPages"))
    if ("total" in attr and total is None) or ("totalPages" in attr and total_pages is None):
        raise _malformed(method)
    return UserPage(rows, total, total_pages, dropped)


def _queried_artist(container: dict[str, Any]) -> str | None:
    attr = container.get("@attr")
    return _text(attr.get("artist")) if isinstance(attr, dict) else None


def _text(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    stripped = value.strip()
    return stripped or None


def _artist_name(value: Any) -> str | None:
    """El artista anidado es `{name}` en unos métodos y `{#text}` en otros `[MEDIDO R8]`."""
    if not isinstance(value, dict):
        return None
    return _text(value.get("name")) or _text(value.get(_TEXT))


def _count(value: Any) -> int | None:
    """Entero no negativo, como `int` o como cadena decimal."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        number = value
    elif isinstance(value, str) and value.strip().isascii() and value.strip().isdigit():
        number = int(value.strip())
    else:
        return None
    return number if number >= 0 else None


def _rank(item: dict[str, Any]) -> int | None:
    attr = item.get("@attr")
    return _count(attr.get("rank")) if isinstance(attr, dict) else None


def _unit_interval(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        number = float(value) if isinstance(value, int | float | str) else None
    except ValueError:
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
