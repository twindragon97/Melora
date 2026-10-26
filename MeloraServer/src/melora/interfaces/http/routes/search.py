"""`GET /api/v1/search` (M7 S14, `m7-search.md` §3.1).

Compone tres piezas ya hechas y no decide nada propio: la búsqueda local de
pistas (S11), la de artistas y álbumes (S12) y la externa (S13). Solo exige
sesión (`requires_session_only`): ninguna permission de ADR-0006 cubre buscar.

**`type`.** Con un chip solo se consulta el tipo pedido, tampoco en local: una
consulta que no se va a pintar no se paga. Los demás bloques viajan vacíos.

**`q`.** Se recorta y debe quedar entre 1 y 200 caracteres, sin caracteres de
control y con la forma normalizada acotada (`search.query_text`); si no, 422.
El tope es de esta frontera (§4.3): S11/S12 solo normalizan.

**Fallo externo.** Nunca cambia el código: S13 ya lo devuelve como `status`, y la
respuesta es 200 con lo local.

**Privacidad.** Ningún registro lleva `q`, ni siquiera en los errores.

**Conexiones (§4.3 punto 8; spec m19 §1.2).** Primero el proveedor, sin conexión.
Después una sola `versioned_read` con lo local, el cruce con el catálogo, las
proyecciones y el estado del usuario, y `version` en la raíz. Los metadatos y la
identidad de artistas van fuera, en una conexión corta. Así la espera no
retiene el pool.
"""

from __future__ import annotations

import logging
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import JSONResponse
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from melora.acquisition.models import OwnJobProgress
from melora.catalog.artist_identity import browse_ids_of_artists, resolve_catalog_artists
from melora.catalog.availability import PlayableAsset
from melora.data.versioned_read import versioned_read
from melora.identity.permission_store import PermissionStore, UnknownUserError
from melora.identity.permissions import Permission, Role
from melora.identity.session_validation import AuthenticatedSession
from melora.interfaces.http.artwork_serving import (
    ArtworkServing,
    RequestArtwork,
    external_source,
    touch_task_of,
)
from melora.interfaces.http.authentication import require_session
from melora.interfaces.http.capability import requires_session_only
from melora.interfaces.http.external_search import (
    ExternalSearchResult,
    ExternalSearchService,
    SearchType,
)
from melora.interfaces.http.local_catalog_search import (
    LocalAlbumHit,
    LocalArtistHit,
    search_local_albums,
    search_local_artists,
)
from melora.interfaces.http.local_track_metadata import (
    LocalTrackMetadata,
    load_local_track_metadata,
)
from melora.interfaces.http.local_track_search import (
    MAX_LOCAL_TRACK_LIMIT,
    LocalTrackHit,
    load_track_projections,
    search_local_tracks,
)
from melora.interfaces.http.problem_json import problem_response
from melora.interfaces.http.progress_cache_access import progress_cache_of
from melora.interfaces.http.rate_limit import RETRY_AFTER_HEADER
from melora.interfaces.http.track_row import (
    SERVED_ACTIONS,
    RowAvailability,
    available_actions,
    track_list_item_body,
    track_object_body,
)
from melora.library.like_store import load_user_states
from melora.library.models import TrackUserState
from melora.media.artwork_store import SourceRef
from melora.platform.errors import DatabaseUnavailableError
from melora.providers.catalog import ImageRef
from melora.realtime.progress_cache import ProgressCache
from melora.search.query_text import is_acceptable_search_text

logger = logging.getLogger(__name__)

MAX_QUERY_LENGTH = 200
# Con `type=all` hay tres bloques en pantalla a la vez; con un chip, uno solo y
# con espacio para más.
LOCAL_RESULTS_WITH_ALL = 10
LOCAL_RESULTS_WITH_CHIP = MAX_LOCAL_TRACK_LIMIT

_DATABASE_UNAVAILABLE_RETRY_AFTER_SECONDS = 5


def request_id_of(request: Request) -> str | None:
    return getattr(request.state, "request_id", None)


def _invalid_query_response(request_id: str | None) -> JSONResponse:
    return problem_response(
        status_code=422,
        title="Solicitud no válida",
        code="validation_error",
        detail=(
            f"El parámetro q debe tener entre 1 y {MAX_QUERY_LENGTH} caracteres, "
            "sin caracteres de control."
        ),
        request_id=request_id,
    )


def database_unavailable_response(request_id: str | None) -> JSONResponse:
    response = problem_response(
        status_code=503,
        title="Servicio no disponible",
        code="unavailable",
        detail="No se pudo completar la operación: la base de datos no está disponible.",
        request_id=request_id,
        retry_after_s=_DATABASE_UNAVAILABLE_RETRY_AFTER_SECONDS,
    )
    response.headers[RETRY_AFTER_HEADER] = str(_DATABASE_UNAVAILABLE_RETRY_AFTER_SECONDS)
    return response


def _local_artist_body(
    artist: LocalArtistHit, artwork: RequestArtwork | None = None
) -> dict[str, object]:
    return {
        "id": str(artist.id),
        "name": artist.name,
        "disambiguation": artist.disambiguation,
        "artwork": None if artwork is None else artwork.artist_artwork(artist.id),
    }


def _local_album_body(
    album: LocalAlbumHit, artwork: RequestArtwork | None = None
) -> dict[str, object]:
    return {
        "id": str(album.id),
        "title": album.title,
        "release_date": album.release_date.isoformat() if album.release_date else None,
        "release_type": album.release_type,
        "edition": album.edition,
        "total_tracks": album.total_tracks,
        "artwork": None if artwork is None else artwork.album_artwork(album.id),
        # Añadidos sobre la forma de lista de M6 (§3.1 permite añadir): sin el
        # artista, dos álbumes homónimos son indistinguibles en una búsqueda.
        "primary_artist_id": str(album.primary_artist_id),
        "primary_artist_name": album.primary_artist_name,
    }


def local_track_row(
    track: LocalTrackMetadata,
    *,
    availability: RowAvailability,
    audio: PlayableAsset | None,
    permissions: frozenset[Permission],
    item_id: str,
    position: int,
    user_state: TrackUserState,
    has_own_active_job: bool = True,
    can_reprioritize_own: bool = False,
    download_progress: OwnJobProgress | None = None,
    artwork: RequestArtwork | None = None,
) -> dict[str, object]:
    """La fila de pista del catálogo de §3.1; la comparte la página externa de álbum (S21).

    Sin `artwork` (historial, playlists, páginas externas: aún sin cablear) las dos
    carátulas salen a `null`.
    """
    row = track_list_item_body(
        # No es el `track_id`: ADR-0011 §10.1 (ver `routes/catalog.py`).
        item_id=item_id,
        position=position,
        track=track_object_body(
            artwork_refs=None if artwork is None else artwork.tracks.get(track.track_id),
            signer=None if artwork is None else artwork.signer,
            track_id=track.track_id,
            title=track.title,
            artists=track.artists,
            album_id=track.album_id,
            album_title=track.album_title,
            duration_ms=track.duration_ms,
            variant=track.variant,
            variant_key=track.variant_key,
            shared_availability=track.shared_availability,
        ),
        row_availability=availability,
        playable_asset=audio,
        actions=available_actions(
            availability,
            permissions=permissions,
            served_actions=SERVED_ACTIONS,
            has_own_active_job=has_own_active_job,
            can_reprioritize_own=can_reprioritize_own,
        ),
        user_state=user_state,
        download_progress=download_progress,
        has_own_active_job=has_own_active_job,
    )
    # §3.1: «con `track_id`».
    row["track_id"] = str(track.track_id)
    return row


def _local_track_rows(
    hits: list[LocalTrackHit],
    metadata: dict[UUID, LocalTrackMetadata],
    permissions: frozenset[Permission],
    user_states: dict[UUID, TrackUserState],
    artwork: RequestArtwork | None = None,
) -> list[dict[str, object]]:
    rows: list[dict[str, object]] = []
    for hit in hits:
        track = metadata.get(hit.track_id)
        if track is None:
            continue
        position = len(rows) + 1
        rows.append(
            local_track_row(
                track,
                availability=hit.availability,
                audio=hit.audio,
                permissions=permissions,
                item_id=f"search-{position}",
                position=position,
                # Indexado, no `.get`: una pista sin estado debe fallar, no emitir `false`.
                user_state=user_states[hit.track_id],
                has_own_active_job=hit.has_own_active_job,
                can_reprioritize_own=hit.can_reprioritize_own,
                download_progress=hit.download_progress,
                artwork=artwork,
            )
        )
    return rows


def external_sources_of(result: ExternalSearchResult) -> list[SourceRef | None]:
    """La imagen elegida de cada fila externa de la búsqueda, para un solo `upsert`."""
    return [
        *(external_source(track.images, "cover") for track in result.tracks),
        *(external_source(artist.images, "artist") for artist in result.artists),
        *(external_source(album.images, "cover") for album in result.albums),
    ]


def _external_bodies(
    result: ExternalSearchResult, artwork: RequestArtwork | None = None
) -> dict[str, list[dict[str, object]]]:
    """Sin `artwork` (o sin imagen aceptable) la clave sale a `null`; nunca `track`."""

    def cover(images: tuple[ImageRef, ...]) -> dict[str, object] | None:
        return None if artwork is None else artwork.external_artwork(images, "cover")

    return {
        "tracks": [
            {
                "video_id": track.video_id,
                "title": track.title,
                "artists": list(track.artists),
                "album_title": track.album_title,
                "duration_ms": track.duration_ms,
                "explicit": track.explicit,
                "artwork": cover(track.images),
            }
            for track in result.tracks
        ],
        "artists": [
            {
                "browse_id": artist.browse_id,
                "name": artist.name,
                "artwork": None
                if artwork is None
                else artwork.external_artwork(artist.images, "artist"),
            }
            for artist in result.artists
        ],
        "albums": [
            {
                "browse_id": album.browse_id,
                "title": album.title,
                "artists": list(album.artists),
                "year": album.year,
                "artwork": cover(album.images),
            }
            for album in result.albums
        ],
    }


def merge_artist_sections(
    local_hits: list[LocalArtistHit],
    external_artists: list[dict[str, object]],
    *,
    browse_ids_of_local: dict[UUID, str],
    catalog_artist_of_browse_id: dict[str, UUID],
    artwork: RequestArtwork | None = None,
) -> tuple[list[dict[str, object]], list[dict[str, object]]]:
    """Un artista, una fila, sin cambiar el contrato (M10 v2 §8.3: aditivo).

    Devuelve `(on_your_server, not_on_your_server_yet)`.

    - Un externo que es un artista del catálogo lleva además `catalog_artist_id`.
    - Un artista local ya cubierto por un externo no se repite en `on_your_server`.
    - Un artista local con canal de YouTube Music que el proveedor no devolvió pasa
      a `not_on_your_server_yet`, **el primero**: es una coincidencia confirmada de
      un artista del que el usuario ya tiene música, y es lo que busca.
    - Un artista local sin canal se queda en `on_your_server` tal cual.
    """
    external = [
        {**item, "catalog_artist_id": str(catalog_artist_of_browse_id[str(item["browse_id"])])}
        if str(item["browse_id"]) in catalog_artist_of_browse_id
        else item
        for item in external_artists
    ]
    covered = set(catalog_artist_of_browse_id.values())
    on_your_server: list[dict[str, object]] = []
    inserted: list[dict[str, object]] = []
    for hit in local_hits:
        if hit.id in covered:
            continue
        browse_id = browse_ids_of_local.get(hit.id)
        if browse_id is None:
            on_your_server.append(_local_artist_body(hit, artwork))
            continue
        # M27: como toda fila externa, lleva `artwork`; aquí la del artista del catálogo.
        inserted.append(
            {
                "browse_id": browse_id,
                "name": hit.name,
                "catalog_artist_id": str(hit.id),
                "artwork": None if artwork is None else artwork.artist_artwork(hit.id),
            }
        )
    return on_your_server, [*inserted, *external]


async def _artist_identities(
    connection: AsyncConnection,
    local_hits: list[LocalArtistHit],
    external_artists: list[dict[str, object]],
) -> tuple[dict[UUID, str], dict[str, UUID]]:
    browse_ids_of_local = await browse_ids_of_artists(connection, [hit.id for hit in local_hits])
    catalog_artist_of_browse_id = await resolve_catalog_artists(
        connection, [str(item["browse_id"]) for item in external_artists]
    )
    return browse_ids_of_local, catalog_artist_of_browse_id


async def _search_local(
    connection: AsyncConnection,
    *,
    session: AuthenticatedSession,
    query: str,
    search_type: SearchType,
    limit: int,
    progress_cache: ProgressCache | None = None,
) -> tuple[list[LocalTrackHit], list[LocalArtistHit], list[LocalAlbumHit]]:
    wants_all = search_type is SearchType.ALL
    tracks = (
        await search_local_tracks(
            connection,
            user_id=session.user_id,
            query=query,
            limit=limit,
            progress_cache=progress_cache,
        )
        if wants_all or search_type is SearchType.SONGS
        else []
    )
    artists = (
        await search_local_artists(connection, query=query, limit=limit)
        if wants_all or search_type is SearchType.ARTISTS
        else []
    )
    albums = (
        await search_local_albums(connection, query=query, limit=limit)
        if wants_all or search_type is SearchType.ALBUMS
        else []
    )
    return tracks, artists, albums


def build_search_router(
    engine: AsyncEngine,
    permission_store: PermissionStore,
    external_search: ExternalSearchService,
    *,
    artwork: ArtworkServing | None = None,
) -> APIRouter:
    """`external_search` es **una sola instancia por proceso**: el limitador vive en ella.

    `artwork` (M27 S8b): sin él las carátulas de lo local siguen a `null`. Las de lo
    externo no son de esta pieza (S9a).
    """
    router = APIRouter()

    @router.get("/api/v1/search", include_in_schema=False, **requires_session_only())
    async def search(
        request: Request,
        q: Annotated[str, Query()],
        search_type: Annotated[SearchType, Query(alias="type")] = SearchType.ALL,
        session: AuthenticatedSession = Depends(require_session),
    ) -> JSONResponse:
        request_id = request_id_of(request)
        query = q.strip()
        if not 1 <= len(query) <= MAX_QUERY_LENGTH or not is_acceptable_search_text(query):
            return _invalid_query_response(request_id)

        limit = LOCAL_RESULTS_WITH_ALL if search_type is SearchType.ALL else LOCAL_RESULTS_WITH_CHIP
        try:
            # Primero el proveedor, sin conexión: esperarlo puede tardar hasta el
            # cupo del executor y dentro de `versioned_read` no cabe E/S externa.
            fetched = await external_search.fetch(
                user_id=session.user_id, query=query, search_type=search_type
            )
            # Una sola transacción para la versión y todo lo que decide el estado
            # de descarga de las filas (spec m19 §1.2).
            async with versioned_read(engine, user_id=session.user_id) as (connection, version):
                track_hits, artist_hits, album_hits = await _search_local(
                    connection,
                    session=session,
                    query=query,
                    search_type=search_type,
                    limit=limit,
                    progress_cache=progress_cache_of(request),
                )
                if fetched.needs_crossing:
                    external = await external_search.cross(
                        connection, user_id=session.user_id, fetched=fetched
                    )
                    # Pistas propias que el proveedor sí dio y la búsqueda local
                    # dejó fuera (límite, trigrama): detrás de las locales, una vez.
                    local_ids = {hit.track_id for hit in track_hits}
                    missing_ids = [
                        track_id
                        for track_id in external.catalog_track_ids
                        if track_id not in local_ids
                    ]
                    if missing_ids:
                        projections = await load_track_projections(
                            connection,
                            user_id=session.user_id,
                            track_ids=missing_ids,
                            progress_cache=progress_cache_of(request),
                        )
                        track_hits = [
                            *track_hits,
                            *(
                                LocalTrackHit(
                                    track_id=track_id,
                                    similarity=0.0,
                                    availability=projections[track_id].availability,
                                    audio=projections[track_id].audio,
                                    has_own_active_job=projections[track_id].has_own_active_job,
                                    can_reprioritize_own=projections[track_id].can_reprioritize_own,
                                    download_progress=projections[track_id].download_progress,
                                )
                                for track_id in missing_ids
                            ),
                        ]
                else:
                    external = ExternalSearchResult(
                        status=fetched.status, artists=fetched.artists, albums=fetched.albums
                    )
                # El estado del solicitante de todas las filas locales, en una
                # sola consulta por página y en la misma foto.
                user_states = (
                    await load_user_states(
                        connection, session.user_id, [hit.track_id for hit in track_hits]
                    )
                    if track_hits
                    else {}
                )
            external_bodies = _external_bodies(external)
            browse_ids_of_local: dict[UUID, str] = {}
            catalog_artist_of_browse_id: dict[str, UUID] = {}
            track_metadata: dict[UUID, LocalTrackMetadata] = {}
            has_artists = bool(artist_hits or external_bodies["artists"])
            if track_hits or has_artists:
                # Metadatos e identidad de artistas: fuera de la transacción de
                # versión, en una conexión corta.
                async with engine.connect() as connection:
                    track_metadata = await load_local_track_metadata(
                        connection, [hit.track_id for hit in track_hits]
                    )
                    if has_artists:
                        browse_ids_of_local, catalog_artist_of_browse_id = (
                            await _artist_identities(
                                connection, artist_hits, external_bodies["artists"]
                            )
                        )
        except (OSError, SQLAlchemyError, DatabaseUnavailableError):
            # Nunca registrar la excepción aquí: `str(SQLAlchemyError)` incluye los
            # parámetros, o sea la consulta del usuario.
            logger.error("search: base de datos no disponible (request_id=%s)", request_id)
            return database_unavailable_response(request_id)

        permissions: frozenset[Permission] = frozenset()
        if track_metadata:
            try:
                effective = await permission_store.load(session.user_id, Role(session.role))
            except UnknownUserError:
                logger.warning("search: la cuenta ya no existe (request_id=%s)", request_id)
                return problem_response(
                    status_code=401,
                    title="No autenticado",
                    code="auth.session_revoked",
                    detail="La sesión ha terminado.",
                    request_id=request_id,
                )
            except DatabaseUnavailableError:
                logger.error(
                    "search: base de datos no disponible al leer permisos (request_id=%s)",
                    request_id,
                )
                return database_unavailable_response(request_id)
            permissions = effective.permissions

        request_artwork: RequestArtwork | None = None
        if artwork is not None:
            try:
                request_artwork = await artwork.load(
                    session,
                    track_ids=[hit.track_id for hit in track_hits],
                    album_ids=[hit.id for hit in album_hits],
                    artist_ids=[hit.id for hit in artist_hits],
                    external_sources=external_sources_of(external),
                )
            except DatabaseUnavailableError:
                logger.error("search: carátulas no disponibles (request_id=%s)", request_id)
                return database_unavailable_response(request_id)
            # Las identidades de artistas ya se leyeron con los cuerpos sin carátula; estos
            # son los definitivos, con el objeto de cada fila externa.
            external_bodies = _external_bodies(external, request_artwork)

        artists_on_server, artists_not_yet = merge_artist_sections(
            artist_hits,
            external_bodies["artists"],
            browse_ids_of_local=browse_ids_of_local,
            catalog_artist_of_browse_id=catalog_artist_of_browse_id,
            artwork=request_artwork,
        )
        return JSONResponse(
            background=touch_task_of(artwork, request_artwork),
            status_code=200,
            content={
                "version": version,
                "query": query,
                "type": search_type.value,
                # D-159: el prototipo no tiene destacado; el campo se conserva.
                "top_result": None,
                "tracks": {
                    "on_your_server": _local_track_rows(
                        track_hits, track_metadata, permissions, user_states, request_artwork
                    ),
                    "not_on_your_server_yet": external_bodies["tracks"],
                },
                "artists": {
                    "on_your_server": artists_on_server,
                    "not_on_your_server_yet": artists_not_yet,
                },
                "albums": {
                    "on_your_server": [_local_album_body(a, request_artwork) for a in album_hits],
                    "not_on_your_server_yet": external_bodies["albums"],
                },
                "external": {"status": external.status.value},
            },
        )

    return router

