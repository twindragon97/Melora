"""Enlace de álbum de Spotify -> álbum guardado en la Biblioteca (M20 S7, spec §1.6).

Lee nombre y artistas del álbum a través del puerto (`PlaylistImportProvider.read_album`), lo busca
en el catálogo externo con el mismo servicio que la búsqueda, decide con la regla de álbum del
buscador de matching (`matching/resolver.py::_pick_album`: título estricto **y** artista solapado,
D-108) y, si la confianza es alta, guarda por el camino de D-257 (`PUT /me/library/external-albums`).

No crea `playlist_import` ni origen (ADR-0032 §5). Este módulo no nombra a Spotify: eso vive en el
proveedor.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from enum import StrEnum

from sqlalchemy.ext.asyncio import AsyncEngine

from melora.catalog.album_import import AlbumNotImportableError, AlbumProviderUnavailableError, plan_album_import
from melora.interfaces.http.artwork_serving import ArtworkServing
from melora.interfaces.http.external_search import ExternalSearchService, ExternalStatus, SearchType
from melora.library.external_album_save import (
    count_recent_imports,
    find_imported_album,
    import_and_save,
    save_existing,
    AlbumImportDailyCapReachedError,
)
from melora.matching.text import artist_set, strict
from melora.providers.catalog import AlbumRef, is_album_browse_id
from melora.providers.playlist_import import AlbumHead

logger = logging.getLogger(__name__)

#: Candidatas que se ofrecen al usuario cuando la coincidencia no es de confianza (spec §1.6).
MAX_CANDIDATES = 5
#: Misma espera que `PUT /external-albums` para el bloqueo de importación.
ALBUM_IMPORT_LOCK_TIMEOUT_MS = 5000


class LinkOutcome(StrEnum):
    SAVED = "saved"
    CHOOSE = "choose"
    NOT_FOUND = "not_found"


class LinkFailure(StrEnum):
    RATE_LIMITED = "rate_limited"
    UNAVAILABLE = "unavailable"
    ALBUM_GONE = "album_gone"
    NOT_IMPORTABLE = "not_importable"
    DAILY_CAP = "daily_cap"


class AlbumLinkError(Exception):
    def __init__(self, failure: LinkFailure, *, limit: int | None = None) -> None:
        super().__init__(failure.value)
        self.failure = failure
        self.limit = limit


@dataclass(frozen=True, slots=True)
class AlbumLinkResult:
    outcome: LinkOutcome
    browse_id: str | None = None
    candidates: tuple[AlbumRef, ...] = ()


def is_confident_match(head: AlbumHead, album: AlbumRef) -> bool:
    """La regla de `_pick_album`: título estricto igual y al menos un artista en común.

    Sin artistas en el origen o en la candidata no se puede verificar, así que no es de confianza
    (el buscador de matching tampoco acepta por título solo cuando hay artistas que comparar).
    """
    if strict(album.title) != strict(head.name):
        return False
    return bool(artist_set(head.artists) & artist_set(album.artists))


def decide(head: AlbumHead, albums: Sequence[AlbumRef]) -> AlbumLinkResult:
    """Álbumes importables, la confianza alta es **exactamente una** candidata que pasa la regla."""
    importable = [album for album in albums if is_album_browse_id(album.browse_id)]
    if not importable:
        return AlbumLinkResult(LinkOutcome.NOT_FOUND)
    passing = [album for album in importable if is_confident_match(head, album)]
    if len(passing) == 1:
        return AlbumLinkResult(LinkOutcome.SAVED, browse_id=passing[0].browse_id)
    others = [album for album in importable if album not in passing]
    return AlbumLinkResult(LinkOutcome.CHOOSE, candidates=tuple([*passing, *others][:MAX_CANDIDATES]))


class SpotifyAlbumLinkService:
    def __init__(
        self,
        engine: AsyncEngine,
        external_search: ExternalSearchService,
        artwork: ArtworkServing | None,
        *,
        daily_cap: int,
    ) -> None:
        self._engine = engine
        self._external_search = external_search
        self._artwork = artwork
        self._daily_cap = daily_cap

    async def find(self, user_id: uuid.UUID, head: AlbumHead) -> AlbumLinkResult:
        """Busca y decide; no escribe nada."""
        query = " ".join([*head.artists[:1], head.name]).strip()
        fetched = await self._external_search.fetch(
            user_id=user_id, query=query, search_type=SearchType.ALBUMS
        )
        if fetched.status is ExternalStatus.RATE_LIMITED:
            raise AlbumLinkError(LinkFailure.RATE_LIMITED)
        if fetched.status is not ExternalStatus.OK:
            raise AlbumLinkError(LinkFailure.UNAVAILABLE)
        return decide(head, fetched.albums)

    async def save(
        self,
        user_id: uuid.UUID,
        session_id: uuid.UUID | None,
        browse_id: str,
        ensure_can_create: Callable[[], Awaitable[None]],
    ) -> uuid.UUID:
        """Camino de D-257. `ensure_can_create` lanza si falta `downloads.request` (sólo al crear)."""
        async with self._engine.connect() as connection:
            existing = await find_imported_album(connection, browse_id)
        if existing is not None:
            return (await save_existing(self._engine, user_id=user_id, album_id=existing)).album_id
        await ensure_can_create()
        async with self._engine.connect() as connection:
            recent = await count_recent_imports(connection, user_id)
        if recent >= self._daily_cap:
            raise AlbumLinkError(LinkFailure.DAILY_CAP, limit=self._daily_cap)
        fetched = await self._external_search.fetch_album(user_id=user_id, browse_id=browse_id)
        if fetched.status is ExternalStatus.RATE_LIMITED:
            raise AlbumLinkError(LinkFailure.RATE_LIMITED)
        if fetched.status is ExternalStatus.NOT_FOUND:
            raise AlbumLinkError(LinkFailure.ALBUM_GONE)
        if fetched.album is None:
            raise AlbumLinkError(LinkFailure.UNAVAILABLE)
        try:
            plan = plan_album_import(fetched.album, audio_versions_resolved=fetched.audio_versions_resolved)
        except AlbumNotImportableError:
            raise AlbumLinkError(LinkFailure.NOT_IMPORTABLE) from None
        except AlbumProviderUnavailableError:
            raise AlbumLinkError(LinkFailure.UNAVAILABLE) from None
        artwork_id = (
            None if self._artwork is None else await self._artwork.register_source(fetched.album.images, "cover")
        )
        try:
            result = await import_and_save(
                self._engine,
                user_id=user_id,
                session_id=session_id,
                plan=plan,
                artwork_id=artwork_id,
                daily_cap=self._daily_cap,
                lock_timeout_ms=ALBUM_IMPORT_LOCK_TIMEOUT_MS,
            )
        except AlbumImportDailyCapReachedError as error:
            raise AlbumLinkError(LinkFailure.DAILY_CAP, limit=error.limit) from None
        return result.album_id
