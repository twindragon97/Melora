"""Proveedor de importación de playlists de Spotify, sin credenciales (M20, S3; D-40).

Escrito desde `docs/specifications/integrations/spotify-import.md` y
`docs/research/spotify-import-2026-10.md` §6, **sin código de Downtify** (GPL-3.0, D-01).

Todo lo que se romperá cuando Spotify cambie vive en este módulo: hosts, rutas del
estado de la página, hash de la consulta persistida, forma de los ítems. Fuera sólo
sale `PlaylistImportResult` (`playlist_import.py`).

Seguridad (spec §2.1, §2.6):

* Las URL se **construyen** desde un id validado; nunca se sigue una que venga del
  usuario ni de una respuesta. `follow_redirects=False`: una redirección se rechaza.
* El token anónimo vive en un objeto local a la lectura, con `repr` ofuscado; no se
  registra, no entra en excepciones y no se persiste.
* El log de una lectura lleva id, ruta, páginas, total y clase de error; nunca la URL
  pegada ni títulos.

Qué de la forma es **medido** (2026-10-28) y qué **supuesto** se detalla junto a cada
función que lo lee.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

import httpx

from melora.library.rules import MAX_ITEMS_PER_PLAYLIST
from melora.providers.playlist_import import (
    AlbumHead,
    Completeness,
    ImportedTrack,
    ImportErrorCode,
    PlaylistHead,
    PlaylistImportError,
    PlaylistImportResult,
    RetrievalPath,
)

logger = logging.getLogger(__name__)

EMBED_URL_TEMPLATE = "https://open.spotify.com/embed/{kind}/{source_id}"
PLAYLIST_PUBLIC_URL_TEMPLATE = "https://open.spotify.com/playlist/{source_id}"
GRAPHQL_URL ="https://api-partner.spotify.com/pathfinder/v1/query"
#: Hash de la consulta persistida `fetchPlaylist`. Caduca con los despliegues del reproductor web.
FETCH_PLAYLIST_HASH = "a65e12194ed5fc443a1cdebed5fabe33ca5b07b987185d63c72483867ad13cb4"
PAGE_SIZE = 100
#: El embed corta en 100 filas (medido): con 100 exactas no se puede saber si faltan.
EMBED_ROW_LIMIT = 100
SAMPLE_SIZE = 10
NAME_MAX_CODE_POINTS = 100
DESCRIPTION_MAX_CODE_POINTS = 300
#: Prefijos de mixes personalizados; **sin verificar** (DM-6). Un falso negativo sólo quita un aviso.
PERSONALIZED_MIX_ID_PREFIXES = ("37i9dQZF1E", "37i9dQZEVX")

MAX_URL_LENGTH = 512
REQUEST_TIMEOUT = httpx.Timeout(10.0, connect=5.0)
MAX_EMBED_BYTES = 5 * 1024 * 1024
MAX_PAGE_BYTES = 2 * 1024 * 1024
TOKEN_RENEW_MARGIN_MS = 60_000
MAX_RETRIES_PER_KIND = 3
MAX_RETRY_AFTER_SECONDS = 30.0
DEFAULT_RETRY_AFTER_SECONDS = 1.0
BACKOFF_SECONDS = (1.0, 2.0, 4.0)

_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)
_BROWSER_HEADERS = {"User-Agent": _USER_AGENT, "Accept-Language": "en-US,en;q=0.9"}

_SPOTIFY_ID = r"[0-9A-Za-z]{22}"
_WEB_URL = re.compile(
    rf"(?:https://)?open\.spotify\.com/(?:intl-[A-Za-z-]{{2,5}}/)?(playlist|album|track)/({_SPOTIFY_ID})(?:[?#].*)?"
)
_URI = re.compile(rf"spotify:(playlist|album|track):({_SPOTIFY_ID})")
_ID_ONLY = re.compile(_SPOTIFY_ID)
_NEXT_DATA = re.compile(r'<script[^>]*\bid="__NEXT_DATA__"[^>]*>(.*?)</script>', re.DOTALL)

_TRACK_URI_PREFIX = "spotify:track:"
_LOCAL_URI_PREFIX = "spotify:local:"
_EPISODE_URI_PREFIX = "spotify:episode:"
_PERSISTED_QUERY_MARKER = b"PersistedQueryNotFound"

#: Rutas conocidas de la entidad en el estado del embed; la primera es la medida.
_ENTITY_PATHS = (
    ("props", "pageProps", "state", "data", "entity"),
    ("props", "pageProps", "entity"),
    ("props", "pageProps", "data", "entity"),
)
_TOKEN_PATH = ("props", "pageProps", "state", "settings", "session")

#: Fallos de la vía completa tras los que sirve el embed (si trae menos de 100 filas).
_FALLBACK_CODES = frozenset(
    {
        ImportErrorCode.PERSISTED_QUERY_NOT_FOUND,
        ImportErrorCode.TOKEN_NOT_FOUND,
        ImportErrorCode.TOKEN_REJECTED,
    }
)


class SpotifyKind(StrEnum):
    PLAYLIST = "playlist"
    ALBUM = "album"
    TRACK = "track"


@dataclass(frozen=True, slots=True)
class SpotifyRef:
    kind: SpotifyKind
    source_id: str


def parse_spotify_url(text: str) -> SpotifyRef:
    """Valida lo pegado por el usuario (spec §1.1) y devuelve sólo tipo e id.

    Host exacto `open.spotify.com`, esquema `https` o ninguno; segmento `intl-xx`
    opcional; query y fragmento se ignoran. Todo lo demás (otros tipos, otros hosts,
    enlaces acortados, ids de otra longitud) es `URL_UNSUPPORTED`.
    """
    stripped = text.strip()
    if len(stripped) > MAX_URL_LENGTH:
        raise PlaylistImportError(ImportErrorCode.URL_UNSUPPORTED)
    match = _WEB_URL.fullmatch(stripped) or _URI.fullmatch(stripped)
    if match is None:
        raise PlaylistImportError(ImportErrorCode.URL_UNSUPPORTED)
    return SpotifyRef(kind=SpotifyKind(match.group(1)), source_id=match.group(2))


def spotify_playlist_url(source_id: str) -> str:
    """Enlace público de «Imported from Spotify» (D-283.3): una sola forma canónica, sin `?si=`."""
    return PLAYLIST_PUBLIC_URL_TEMPLATE.format(source_id=source_id)


def spotify_track_uri(source_id: str) -> str:
    """Referencia de origen de un expediente de importación de una pista (`source_reference`)."""
    return _TRACK_URI_PREFIX + source_id


def is_personalized_mix(source_id: str) -> bool:
    return source_id.startswith(PERSONALIZED_MIX_ID_PREFIXES)


def trim_to_code_points(text: str, limit: int) -> tuple[str, bool]:
    """Recorta por puntos de código (`str` de Python ya indexa así), nunca por unidades UTF-16."""
    if len(text) <= limit:
        return text, False
    return text[:limit], True


class _AccessToken:
    """Token anónimo: sólo en memoria y con `repr` que no lo enseña."""

    __slots__ = ("_value", "expires_at_ms")

    def __init__(self, value: str, expires_at_ms: int | None) -> None:
        self._value = value
        self.expires_at_ms = expires_at_ms

    def authorization(self) -> str:
        return f"Bearer {self._value}"

    def __repr__(self) -> str:
        return "<AccessToken redacted>"


@dataclass(frozen=True, slots=True)
class _Embed:
    entity: dict[str, Any]
    token: _AccessToken | None


@dataclass(frozen=True, slots=True)
class _Response:
    status: int
    body: bytes


class _ItemKind(StrEnum):
    TRACK = "track"
    LOCAL = "local"
    EPISODE = "episode"


@dataclass(slots=True)
class _Progress:
    """Lo que se sabe de la lectura cuando falla la vía completa (para validar el embed)."""

    declared_total: int | None = None
    pages: int = 0


@dataclass(slots=True)
class _Collected:
    name: str
    description: str | None
    owner_name: str | None
    revision_id: str | None
    declared_total: int
    tracks: list[ImportedTrack]
    skipped_local: int
    skipped_episode: int
    pages: int
    path: RetrievalPath


class _TokenHolder:
    """Entrega un token vigente, renovándolo (releyendo el embed) antes de que caduque."""

    def __init__(
        self,
        token: _AccessToken,
        reload_token: Callable[[], Awaitable[_AccessToken]],
        clock: Callable[[], float],
    ) -> None:
        self._token = token
        self._reload_token = reload_token
        self._clock = clock

    @property
    def token(self) -> _AccessToken:
        return self._token

    async def ensure_fresh(self) -> None:
        expires_at_ms = self._token.expires_at_ms
        if expires_at_ms is not None and self._clock() * 1000 >= expires_at_ms - TOKEN_RENEW_MARGIN_MS:
            await self.renew()

    async def renew(self) -> None:
        self._token = await self._reload_token()


def _dig(node: object, path: tuple[str, ...]) -> object:
    for key in path:
        if not isinstance(node, dict):
            return None
        node = node.get(key)
    return node


def _changed() -> PlaylistImportError:
    return PlaylistImportError(ImportErrorCode.PROVIDER_CHANGED)


def _text(value: object) -> str:
    if not isinstance(value, str):
        raise _changed()
    return value


def _optional_text(value: object) -> str | None:
    return value if isinstance(value, str) and value else None


def _classify(uri: object, typename: object) -> _ItemKind:
    """Spec §2.2: por `uri` primero, por `__typename` sólo si falta; el resto es `provider_changed`."""
    if uri is not None:
        if not isinstance(uri, str):
            raise _changed()
        if uri.startswith(_TRACK_URI_PREFIX):
            return _ItemKind.TRACK
        if uri.startswith(_LOCAL_URI_PREFIX):
            return _ItemKind.LOCAL
        if uri.startswith(_EPISODE_URI_PREFIX):
            return _ItemKind.EPISODE
        raise _changed()
    by_typename = {"Track": _ItemKind.TRACK, "LocalTrack": _ItemKind.LOCAL, "Episode": _ItemKind.EPISODE}
    if isinstance(typename, str) and typename in by_typename:
        return by_typename[typename]
    raise _changed()


def _track_id_from_uri(uri: str) -> str:
    source_track_id = uri[len(_TRACK_URI_PREFIX) :]
    if _ID_ONLY.fullmatch(source_track_id) is None:
        raise _changed()
    return source_track_id


def _graphql_track(data: dict[str, Any], position: int) -> ImportedTrack:
    """SUPUESTO (sólo las claves de primer nivel están medidas): `artists.items[].profile.name`,
    `albumOfTrack.name`, `trackDuration.totalMilliseconds`, `contentRating.label`."""
    uri = _text(data.get("uri"))
    title = _text(data.get("name"))
    artists_node = _dig(data, ("artists", "items"))
    artists: list[str] = []
    if isinstance(artists_node, list):
        for artist in artists_node:
            name = _dig(artist, ("profile", "name"))
            if isinstance(name, str) and name:
                artists.append(name)
    duration = _dig(data, ("trackDuration", "totalMilliseconds"))
    return ImportedTrack(
        position=position,
        title=title,
        artists=tuple(artists),
        album=_optional_text(_dig(data, ("albumOfTrack", "name"))),
        duration_ms=duration if isinstance(duration, int) and not isinstance(duration, bool) else None,
        explicit=_dig(data, ("contentRating", "label")) == "EXPLICIT",
        source_track_id=_track_id_from_uri(uri),
        source_uri=uri,
    )


def _embed_track(row: dict[str, Any], position: int) -> ImportedTrack:
    """Filas del embed (medido: sin artistas ni álbum). SUPUESTO: `duration` en milisegundos;
    los artistas salen de `subtitle` partido por comas (más débil para el matching)."""
    uri = _text(row.get("uri"))
    title = _text(row.get("title"))
    subtitle = row.get("subtitle")
    artists = tuple(part.strip() for part in subtitle.split(",") if part.strip()) if isinstance(subtitle, str) else ()
    duration = row.get("duration")
    return ImportedTrack(
        position=position,
        title=title,
        artists=artists,
        album=None,
        duration_ms=duration if isinstance(duration, int) and not isinstance(duration, bool) else None,
        explicit=row.get("isExplicit") is True,
        source_track_id=_track_id_from_uri(uri),
        source_uri=uri,
    )


class SpotifyImportProvider:
    """`PlaylistImportProvider` de Spotify. Un cliente HTTP propio, sin redirecciones."""

    def __init__(
        self,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        clock: Callable[[], float] = time.time,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        max_items: int = MAX_ITEMS_PER_PLAYLIST,
    ) -> None:
        self._client = httpx.AsyncClient(
            transport=transport,
            follow_redirects=False,
            timeout=REQUEST_TIMEOUT,
            headers=_BROWSER_HEADERS,
        )
        self._clock = clock
        self._sleep = sleep
        self._max_items = max_items

    async def aclose(self) -> None:
        await self._client.aclose()

    async def read_playlist_head(self, source_id: str) -> PlaylistHead:
        collected = await self._collect(source_id, first_page_only=True)
        name, name_truncated = trim_to_code_points(collected.name, NAME_MAX_CODE_POINTS)
        description, description_truncated = _trim_description(collected.description)
        return PlaylistHead(
            source_id=source_id,
            name=name,
            name_truncated=name_truncated,
            description=description,
            description_truncated=description_truncated,
            owner_name=collected.owner_name,
            declared_total=collected.declared_total,
            skipped_local=collected.skipped_local,
            skipped_episode=collected.skipped_episode,
            is_personalized_mix=is_personalized_mix(source_id),
            sample=tuple(collected.tracks[:SAMPLE_SIZE]),
            retrieval_path=collected.path,
        )

    async def read_playlist(self, source_id: str) -> PlaylistImportResult:
        collected = await self._collect(source_id, first_page_only=False)
        seen = len(collected.tracks) + collected.skipped_local + collected.skipped_episode
        if seen < collected.declared_total:
            raise PlaylistImportError(ImportErrorCode.INCOMPLETE_RESULT)
        name, name_truncated = trim_to_code_points(collected.name, NAME_MAX_CODE_POINTS)
        description, description_truncated = _trim_description(collected.description)
        return PlaylistImportResult(
            source="spotify",
            source_id=source_id,
            name=name,
            name_truncated=name_truncated,
            description=description,
            description_truncated=description_truncated,
            owner_name=collected.owner_name,
            revision_id=collected.revision_id,
            declared_total=collected.declared_total,
            tracks=tuple(collected.tracks),
            skipped_local=collected.skipped_local,
            skipped_episode=collected.skipped_episode,
            is_personalized_mix=is_personalized_mix(source_id),
            completeness=Completeness.COMPLETE,
            retrieval_path=collected.path,
            pages_read=collected.pages,
            fetched_at=datetime.fromtimestamp(self._clock(), tz=UTC),
        )

    async def read_album(self, source_id: str) -> AlbumHead:
        """Nombre y artistas del álbum, sólo del embed (no hay consulta persistida de álbum medida).

        SUPUESTO (la sonda sólo midió playlists): misma entidad que la playlist, con `type` "album",
        `name`/`title`, artistas en `authors[].name` o en `subtitle` separados por comas, y `trackList`
        presente. Si la forma no encaja es `provider_changed`/`embed_shape_changed`, nunca un
        álbum vacío en silencio.
        """
        if _ID_ONLY.fullmatch(source_id) is None:
            raise PlaylistImportError(ImportErrorCode.URL_UNSUPPORTED)
        try:
            embed = await self._fetch_embed(SpotifyKind.ALBUM, source_id)
            head = _album_head(source_id, embed.entity)
        except PlaylistImportError as error:
            logger.warning("spotify_import: id=%s kind=album fallo=%s", source_id, error.code.value)
            raise
        logger.info("spotify_import: id=%s kind=album", source_id)
        return head

    async def read_track(self, source_id: str) -> ImportedTrack:
        """Una pista, sólo del embed (enlace de canción, spec §1.7).

        SUPUESTO (la sonda sólo midió playlists): la entidad del embed de pista usa la ruta de
        siempre con `type` "track", `uri`, `name`/`title`, artistas en `artists[].name` o en `subtitle`
        separados por comas, `duration` en ms e `isExplicit`. Si la forma no encaja, o el `uri` no es
        el pedido, falla con `provider_changed`/`embed_shape_changed`: nunca una pista vacía o ajena.
        """
        if _ID_ONLY.fullmatch(source_id) is None:
            raise PlaylistImportError(ImportErrorCode.URL_UNSUPPORTED)
        try:
            embed = await self._fetch_embed(SpotifyKind.TRACK, source_id)
            track = _track_from_entity(source_id, embed.entity)
        except PlaylistImportError as error:
            logger.warning("spotify_import: id=%s kind=track fallo=%s", source_id, error.code.value)
            raise
        logger.info("spotify_import: id=%s kind=track", source_id)
        return track

    async def _collect(self, source_id: str, *, first_page_only: bool) -> _Collected:
        if _ID_ONLY.fullmatch(source_id) is None:
            raise PlaylistImportError(ImportErrorCode.URL_UNSUPPORTED)
        progress = _Progress()
        try:
            embed = await self._fetch_embed(SpotifyKind.PLAYLIST, source_id)
            try:
                collected = await self._collect_graphql(source_id, embed, progress, first_page_only)
            except PlaylistImportError as error:
                if error.code not in _FALLBACK_CODES:
                    raise
                try:
                    collected = self._collect_from_embed(embed, progress)
                except PlaylistImportError as fallback_error:
                    # El fallo útil para operar es el de la vía completa: queda en `__cause__`.
                    raise fallback_error from error
        except PlaylistImportError as error:
            cause = error.__cause__
            logger.warning(
                "spotify_import: id=%s fallo=%s causa=%s paginas=%d total=%s",
                source_id,
                error.code.value,
                cause.code.value if isinstance(cause, PlaylistImportError) else None,
                progress.pages,
                progress.declared_total,
            )
            raise
        logger.info(
            "spotify_import: id=%s ruta=%s paginas=%d total=%d",
            source_id,
            collected.path.value,
            collected.pages,
            collected.declared_total,
        )
        return collected

    # --- vía completa (pathfinder) -------------------------------------------------

    async def _collect_graphql(
        self, source_id: str, embed: _Embed, progress: _Progress, first_page_only: bool
    ) -> _Collected:
        if embed.token is None:
            raise PlaylistImportError(ImportErrorCode.TOKEN_NOT_FOUND)

        async def reload_token() -> _AccessToken:
            renewed = await self._fetch_embed(SpotifyKind.PLAYLIST, source_id)
            if renewed.token is None:
                raise PlaylistImportError(ImportErrorCode.TOKEN_NOT_FOUND)
            return renewed.token

        holder = _TokenHolder(embed.token, reload_token, self._clock)
        uri = f"spotify:playlist:{source_id}"
        max_pages = self._max_items // PAGE_SIZE + 2
        offset = 0
        header: dict[str, Any] | None = None
        total = 0
        tracks: list[ImportedTrack] = []
        skipped_local = 0
        skipped_episode = 0
        while True:
            page = await self._fetch_page(holder, uri, offset)
            progress.pages += 1
            if header is None:
                header = page
                total = _total_count(page)
                progress.declared_total = total
                if total > self._max_items:
                    raise PlaylistImportError(ImportErrorCode.TOO_LARGE)
            items = _page_items(page)
            if not items:
                break
            for item in items:
                kind, data = _item_data(item)
                if kind is _ItemKind.LOCAL:
                    skipped_local += 1
                elif kind is _ItemKind.EPISODE:
                    skipped_episode += 1
                else:
                    tracks.append(_graphql_track(data, len(tracks)))
            offset += len(items)
            if first_page_only or offset >= total or progress.pages >= max_pages:
                break
        return _Collected(
            name=_text(header.get("name")) if header else "",
            description=_optional_text(header.get("description")) if header else None,
            owner_name=_optional_text(_dig(header, ("ownerV2", "data", "name"))),
            revision_id=_optional_text(header.get("revisionId")) if header else None,
            declared_total=total,
            tracks=tracks,
            skipped_local=skipped_local,
            skipped_episode=skipped_episode,
            pages=progress.pages,
            path=RetrievalPath.GRAPHQL,
        )

    async def _fetch_page(self, holder: _TokenHolder, uri: str, offset: int) -> dict[str, Any]:
        """Una página con la renovación de spec §2.1: antes si caduca, y tras 401/403 una vez."""
        await holder.ensure_fresh()
        params = {
            "operationName": "fetchPlaylist",
            "variables": json.dumps(
                {
                    "uri": uri,
                    "offset": offset,
                    "limit": PAGE_SIZE,
                    "enableWatchFeedEntrypoint": False,
                    "includeEpisodeContentRatingsV2": False,
                },
                separators=(",", ":"),
            ),
            "extensions": json.dumps(
                {"persistedQuery": {"version": 1, "sha256Hash": FETCH_PLAYLIST_HASH}},
                separators=(",", ":"),
            ),
        }
        renewed_after_rejection = False
        while True:
            headers = {"Authorization": holder.token.authorization(), "app-platform": "WebPlayer"}
            response = await self._send(GRAPHQL_URL, params=params, headers=headers, max_bytes=MAX_PAGE_BYTES)
            if response.status not in (401, 403):
                break
            if renewed_after_rejection:
                raise PlaylistImportError(ImportErrorCode.TOKEN_REJECTED)
            await holder.renew()
            renewed_after_rejection = True
        return _playlist_from_response(response)

    # --- embed ---------------------------------------------------------------------

    async def _fetch_embed(self, kind: SpotifyKind, source_id: str) -> _Embed:
        url = EMBED_URL_TEMPLATE.format(kind=kind.value, source_id=source_id)
        response = await self._send(url, params=None, headers=None, max_bytes=MAX_EMBED_BYTES)
        if response.status == 404:
            raise PlaylistImportError(ImportErrorCode.NOT_FOUND)
        if response.status != 200:
            raise PlaylistImportError(
                ImportErrorCode.UPSTREAM_UNAVAILABLE if response.status in (401, 403) else ImportErrorCode.PROVIDER_CHANGED
            )
        return _parse_embed(response.body)

    def _collect_from_embed(self, embed: _Embed, progress: _Progress) -> _Collected:
        """Sólo si el embed trae menos de 100 filas (a 100 exactas puede estar cortado)."""
        rows = embed.entity.get("trackList")
        if not isinstance(rows, list):
            raise PlaylistImportError(ImportErrorCode.EMBED_SHAPE_CHANGED)
        if len(rows) >= EMBED_ROW_LIMIT:
            raise PlaylistImportError(ImportErrorCode.INCOMPLETE_RESULT)
        if progress.declared_total is not None and len(rows) < progress.declared_total:
            raise PlaylistImportError(ImportErrorCode.INCOMPLETE_RESULT)
        tracks: list[ImportedTrack] = []
        skipped_local = 0
        skipped_episode = 0
        for row in rows:
            if not isinstance(row, dict):
                raise _changed()
            kind = _classify(row.get("uri"), None)
            if kind is _ItemKind.LOCAL:
                skipped_local += 1
            elif kind is _ItemKind.EPISODE:
                skipped_episode += 1
            else:
                tracks.append(_embed_track(row, len(tracks)))
        name = embed.entity.get("name", embed.entity.get("title"))
        # SUPUESTO: `authors` es una lista de {name}; el embed no trae descripción (medido: sin la clave).
        authors = embed.entity.get("authors")
        owner_name = _optional_text(_dig(authors[0], ("name",))) if isinstance(authors, list) and authors else None
        return _Collected(
            name=_text(name),
            description=None,
            owner_name=owner_name,
            revision_id=None,
            declared_total=len(rows),
            tracks=tracks,
            skipped_local=skipped_local,
            skipped_episode=skipped_episode,
            pages=progress.pages,
            path=RetrievalPath.EMBED_FALLBACK,
        )

    # --- HTTP ----------------------------------------------------------------------

    async def _send(
        self,
        url: str,
        *,
        params: dict[str, str] | None,
        headers: dict[str, str] | None,
        max_bytes: int,
    ) -> _Response:
        """GET con reintentos acotados (spec §2.1). Devuelve 2xx y los 4xx que decide el llamador."""
        rate_limit_retries = 0
        upstream_retries = 0
        while True:
            try:
                status, retry_after, body, oversized = await self._attempt(url, params, headers, max_bytes)
            except httpx.RequestError:
                if upstream_retries >= MAX_RETRIES_PER_KIND:
                    raise PlaylistImportError(ImportErrorCode.UPSTREAM_UNAVAILABLE) from None
                await self._sleep(BACKOFF_SECONDS[upstream_retries])
                upstream_retries += 1
                continue
            if 300 <= status < 400:
                raise PlaylistImportError(ImportErrorCode.REDIRECT_REJECTED)
            if status == 429:
                if rate_limit_retries >= MAX_RETRIES_PER_KIND:
                    raise PlaylistImportError(ImportErrorCode.RATE_LIMITED)
                await self._sleep(_retry_after_seconds(retry_after))
                rate_limit_retries += 1
                continue
            if status >= 500:
                if upstream_retries >= MAX_RETRIES_PER_KIND:
                    raise PlaylistImportError(ImportErrorCode.UPSTREAM_UNAVAILABLE)
                await self._sleep(BACKOFF_SECONDS[upstream_retries])
                upstream_retries += 1
                continue
            if oversized and status < 300:
                raise _changed()
            return _Response(status=status, body=body)

    async def _attempt(
        self,
        url: str,
        params: dict[str, str] | None,
        headers: dict[str, str] | None,
        max_bytes: int,
    ) -> tuple[int, str | None, bytes, bool]:
        async with self._client.stream("GET", url, params=params, headers=headers) as response:
            body = bytearray()
            async for chunk in response.aiter_bytes():
                body.extend(chunk)
                if len(body) > max_bytes:
                    return response.status_code, response.headers.get("Retry-After"), b"", True
            return response.status_code, response.headers.get("Retry-After"), bytes(body), False


def _track_from_entity(source_id: str, entity: dict[str, Any]) -> ImportedTrack:
    if entity.get("type") != "track":
        raise _changed()
    uri = _text(entity.get("uri"))
    if _track_id_from_uri(uri) != source_id:
        raise _changed()
    title = _text(entity.get("name", entity.get("title")))
    artists_node = entity.get("artists")
    subtitle = entity.get("subtitle")
    if isinstance(artists_node, list):
        artists = tuple(n for artist in artists_node if (n := _optional_text(_dig(artist, ("name",)))) is not None)
    elif isinstance(subtitle, str):
        artists = tuple(part.strip() for part in subtitle.split(",") if part.strip())
    else:
        raise PlaylistImportError(ImportErrorCode.EMBED_SHAPE_CHANGED)
    duration = entity.get("duration")
    return ImportedTrack(
        position=0,
        title=title,
        artists=artists,
        album=None,
        duration_ms=duration if isinstance(duration, int) and not isinstance(duration, bool) else None,
        explicit=entity.get("isExplicit") is True,
        source_track_id=source_id,
        source_uri=uri,
    )


def _album_head(source_id: str, entity: dict[str, Any]) -> AlbumHead:
    entity_type = entity.get("type")
    if entity_type is not None and entity_type != "album":
        raise _changed()
    if not isinstance(entity.get("trackList"), list):
        raise PlaylistImportError(ImportErrorCode.EMBED_SHAPE_CHANGED)
    name = _text(entity.get("name", entity.get("title")))
    authors = entity.get("authors")
    subtitle = entity.get("subtitle")
    if isinstance(authors, list):
        artists = tuple(n for author in authors if (n := _optional_text(_dig(author, ("name",)))) is not None)
    elif isinstance(subtitle, str):
        artists = tuple(part.strip() for part in subtitle.split(",") if part.strip())
    else:
        artists = ()
    return AlbumHead(source_id=source_id, name=name, artists=artists)


def _retry_after_seconds(value: str | None) -> float:
    try:
        seconds = float(value) if value is not None else DEFAULT_RETRY_AFTER_SECONDS
    except ValueError:
        return DEFAULT_RETRY_AFTER_SECONDS
    if seconds != seconds or seconds < 0:  # NaN o negativo
        return DEFAULT_RETRY_AFTER_SECONDS
    return min(seconds, MAX_RETRY_AFTER_SECONDS)


def _trim_description(description: str | None) -> tuple[str | None, bool]:
    if description is None:
        return None, False
    return trim_to_code_points(description, DESCRIPTION_MAX_CODE_POINTS)


def _parse_embed(body: bytes) -> _Embed:
    """MEDIDO: `__NEXT_DATA__`, entidad en `props.pageProps.state.data.entity`, sesión en
    `props.pageProps.state.settings.session` con `accessToken` y `accessTokenExpirationTimestampMs`."""
    match = _NEXT_DATA.search(body.decode("utf-8", errors="replace"))
    if match is None:
        raise PlaylistImportError(ImportErrorCode.EMBED_SHAPE_CHANGED)
    try:
        payload = json.loads(match.group(1))
    except (ValueError, RecursionError):
        raise PlaylistImportError(ImportErrorCode.EMBED_SHAPE_CHANGED) from None
    entity: dict[str, Any] | None = None
    for path in _ENTITY_PATHS:
        candidate = _dig(payload, path)
        if isinstance(candidate, dict):
            entity = candidate
            break
    if entity is None:
        raise PlaylistImportError(ImportErrorCode.EMBED_SHAPE_CHANGED)
    return _Embed(entity=entity, token=_token_from_session(_dig(payload, _TOKEN_PATH)))


def _token_from_session(session: object) -> _AccessToken | None:
    if not isinstance(session, dict):
        return None
    value = session.get("accessToken")
    if not isinstance(value, str) or not value:
        return None
    expires = session.get("accessTokenExpirationTimestampMs")
    expires_at_ms = expires if isinstance(expires, int) and not isinstance(expires, bool) else None
    return _AccessToken(value, expires_at_ms)


def _playlist_from_response(response: _Response) -> dict[str, Any]:
    """MEDIDO: `data.playlistV2` con `name, description, ownerV2, images, revisionId, content`.
    SUPUESTO: `ownerV2.data.name`, y que un hash caducado se anuncia con `PersistedQueryNotFound`
    en el cuerpo (el texto se busca en bruto: no se ha grabado)."""
    if response.status != 200:
        if _PERSISTED_QUERY_MARKER in response.body:
            raise PlaylistImportError(ImportErrorCode.PERSISTED_QUERY_NOT_FOUND)
        raise _changed()
    try:
        payload = json.loads(response.body)
    except (ValueError, RecursionError):
        raise _changed() from None
    if isinstance(payload, dict) and payload.get("errors"):
        errors_raw = json.dumps(payload["errors"]).encode()
        if _PERSISTED_QUERY_MARKER in errors_raw:
            raise PlaylistImportError(ImportErrorCode.PERSISTED_QUERY_NOT_FOUND)
        raise _changed()
    playlist = _dig(payload, ("data", "playlistV2"))
    if not isinstance(playlist, dict):
        raise _changed()
    return playlist


def _total_count(playlist: dict[str, Any]) -> int:
    total = _dig(playlist, ("content", "totalCount"))
    if not isinstance(total, int) or isinstance(total, bool) or total < 0:
        raise _changed()
    return total


def _page_items(playlist: dict[str, Any]) -> list[Any]:
    items = _dig(playlist, ("content", "items"))
    if not isinstance(items, list):
        raise _changed()
    return items


def _item_data(item: object) -> tuple[_ItemKind, dict[str, Any]]:
    data = _dig(item, ("itemV2", "data"))
    if not isinstance(data, dict):
        raise _changed()
    return _classify(data.get("uri"), data.get("__typename")), data
