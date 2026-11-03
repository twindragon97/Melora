"""Proveedor de búsqueda que se construye en la primera llamada (M7 S14).

`create_app()` no puede construir el proveedor real al arrancar: `ytmusicapi` vive
en la imagen y no en el host de la batería, y arrancar el proceso `api` no debe
depender de un proveedor externo (mismo motivo que
`ResolutionService._catalog_provider`). `ExternalSearchService` pide una
instancia, no una fábrica, así que se le da esta, que solo delega.

Solo expone lo que la búsqueda usa. El cierre del proveedor lo hace quien lo
comparte (`ResolutionService.aclose`): `create_app` pasa a los dos la misma
fábrica memoizada, de modo que hay una sola instancia y un solo cierre.
"""

from __future__ import annotations

from collections.abc import Callable

from melora.providers.catalog import (
    DEFAULT_LANGUAGE,
    AlbumDetail,
    AlbumRef,
    ArtistPage,
    ArtistRef,
    CandidateTrack,
    ExternalArtistRef,
    GenreKey,
    MusicCatalogProvider,
    SearchKind,
    SongDetails,
)


class LazyCatalogProvider:
    def __init__(self, factory: Callable[[], MusicCatalogProvider]) -> None:
        self._factory = factory

    async def search_tracks(
        self, query: str, *, limit: int, kind: SearchKind = SearchKind.SONGS
    ) -> tuple[CandidateTrack, ...]:
        return await self._factory().search_tracks(query, limit=limit, kind=kind)

    async def search_artists(self, query: str, *, limit: int) -> tuple[ExternalArtistRef, ...]:
        return await self._factory().search_artists(query, limit=limit)

    async def search_albums(self, query: str, *, limit: int) -> tuple[AlbumRef, ...]:
        return await self._factory().search_albums(query, limit=limit)

    async def get_artist(self, browse_id: str, *, language: str = DEFAULT_LANGUAGE) -> ArtistPage:
        return await self._factory().get_artist(browse_id, language=language)

    async def get_song_details(self, video_id: str) -> SongDetails:
        return await self._factory().get_song_details(video_id)

    async def get_first_artist_credit(self, video_id: str) -> ArtistRef | None:
        return await self._factory().get_first_artist_credit(video_id)

    async def get_album(self, browse_id: str) -> AlbumDetail | None:
        return await self._factory().get_album(browse_id)

    async def get_album_audio_tracks(
        self,
        playlist_id: str,
        *,
        expected_count: int,
        fallback_artists: tuple[ArtistRef, ...],
    ) -> tuple[CandidateTrack, ...]:
        return await self._factory().get_album_audio_tracks(
            playlist_id, expected_count=expected_count, fallback_artists=fallback_artists
        )

    async def get_genre_tracks(self, genre: GenreKey) -> tuple[CandidateTrack, ...]:
        return await self._factory().get_genre_tracks(genre)

    async def duration_of(self, video_id: str) -> int | None:
        return await self._factory().duration_of(video_id)
