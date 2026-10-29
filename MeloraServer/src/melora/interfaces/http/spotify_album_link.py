"""Enlace de álbum de Spotify -> álbum guardado en la Biblioteca (M20 S7, spec §1.6).

Lee nombre y artistas del álbum a través del puerto (`PlaylistImportProvider.read_album`), lo busca
en el catálogo externo con el mismo servicio que la búsqueda, decide con la regla de álbum del
buscador de matching (`matching/resolver.py::_pick_album`: título estricto **y** artista solapado,
D-108) y, si la confianza es alta, guarda por el camino de D-257 (`ExternalAlbumSaver`, el mismo del `PUT`).

No crea `playlist_import` ni origen (ADR-0032 §5). Este módulo no nombra a Spotify: eso vive en el
proveedor.
"""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from enum import StrEnum

from melora.interfaces.http.external_album_saver import AlbumSaveError, AlbumSaveFailure, ExternalAlbumSaver
from melora.interfaces.http.external_search import ExternalSearchService, ExternalStatus, SearchType
from melora.matching.text import artist_set, strict
from melora.providers.catalog import AlbumRef, is_album_browse_id
from melora.providers.playlist_import import AlbumHead

#: Candidatas que se ofrecen al usuario cuando la coincidencia no es de confianza (spec §1.6).
MAX_CANDIDATES = 5


class LinkOutcome(StrEnum):
    SAVED = "saved"
    CHOOSE = "choose"
    NOT_FOUND = "not_found"


#: Los fallos de guardar y de buscar son los del guardado compartido (`external_album_saver`).
LinkFailure = AlbumSaveFailure
AlbumLinkError = AlbumSaveError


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
    def __init__(self, external_search: ExternalSearchService, saver: ExternalAlbumSaver) -> None:
        self._external_search = external_search
        self._saver = saver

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
        ensure_can_create: Callable[[], Awaitable[object]],
    ) -> uuid.UUID:
        """Camino de D-257, el mismo código que `PUT /me/library/external-albums`."""
        return (await self._saver.save(user_id, session_id, browse_id, ensure_can_create)).album_id
