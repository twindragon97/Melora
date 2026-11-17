"""Likes de la biblioteca propia (M10 S5 y S6, `m10-saves.md` §2.2).

Lectura (S6): `GET /api/v1/me/library/tracks` (Liked Songs, keyset por
`(liked_at, track_id)` descendente) y `GET …/tracks/contains?ids=`. Solo
sesión: leer lo propio no exige `library.manage.own`. Los metadatos se cargan
**por id, sin filtro de visibilidad** (`load_local_track_metadata` y
`load_track_projections` no lo tienen; el filtro D-150 vive en
`search_local_tracks`), así que una pista likeada que dejó de verse **sigue** en
la página (§2.2.2). `contains` solo mira `track_like` del solicitante.

Escrituras (S5): `PUT` y `DELETE /api/v1/me/library/tracks?id=<uuid>`. El `user_id` sale de la
sesión; el id de la pista va en la **query** y no en la ruta, porque la ruta sale
en los logs junto a la petición y la query se tapa entera (M8 §1.1). Sin cuerpo:
`RequestBodyLimitMiddleware` rechaza con 413 un `PUT` con cuerpo no vacío
(`LIBRARY_WRITE_BODY_LIMIT_BYTES = 0`) antes de leerlo. `DELETE` está en
`_BODYLESS_METHODS`, que sólo le aplica el tope global: un `DELETE` con cuerpo
pequeño no recibe 413 y el handler lo ignora (igual que los de playlists).

Idempotentes: dar like dos veces responde 200 con la fecha **original** y quitar
uno ausente responde 204. Quién puede recibir like lo decide
`is_track_addable_by_user` (D-186: sin audio sí; D-188: externas nunca), que
incluye «ya likeada por ti»; así un `PUT` sobre un like que ya existe no se
rechaza porque la pista haya dejado de verse. Inexistente y no añadible dan el
mismo 404, sin oráculo. `DELETE` nunca comprueba visibilidad.

Álbumes guardados y artistas seguidos (S9): `GET`/`PUT`/`DELETE` en
`…/albums` y `…/artists`, con la misma forma (id en la query, sin cuerpo,
idempotentes, límite de escritura propio). Guardar exige que el álbum exista (Q4);
seguir exige que el artista sea visible (`artist_visible_sql`, D-193), y oculto e
inexistente dan el mismo 404. Los listados no filtran por visibilidad: lo ya
guardado o seguido sigue en la lista.

Privacidad: un like es dato privado (sin `audit_event`), y ningún registro lleva
el id de la pista junto al usuario.
"""

from __future__ import annotations

import logging
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.responses import JSONResponse
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine

from melora.catalog.album_copy_read import browse_ids_by_album_id
from melora.catalog.artist_identity import resolve_live_artist_id
from melora.catalog.queries import (
    AlbumWithPrimaryArtist,
    ArtistSummary,
    load_albums_with_primary_artist,
    load_artist_summaries,
    load_visible_artist_summaries,
)
from melora.data.versioned_read import versioned_read
from melora.identity.permission_store import PermissionStore, UnknownUserError
from melora.identity.permissions import Permission, Role
from melora.identity.session_validation import AuthenticatedSession
from melora.interfaces.http.artwork_serving import ArtworkServing, RequestArtwork, touch_task_of
from melora.interfaces.http.authentication import require_session
from melora.interfaces.http.capability import requires_permission, requires_session_only
from melora.interfaces.http.follow_identity import (
    count_external_follow_identities,
    unfollow_catalog_identity,
)
from melora.acquisition.store import resolve_live_track_ids
from melora.interfaces.http.listen_visibility import is_track_addable_by_user
from melora.interfaces.http.local_track_metadata import (
    LocalTrackMetadata,
    load_local_track_metadata,
)
from melora.interfaces.http.list_bulk import ListBulkInfo, liked_source, load_list_bulk_info
from melora.interfaces.http.local_track_search import TrackProjection, load_track_projections
from melora.interfaces.http.progress_cache_access import progress_cache_of
from melora.interfaces.http.track_row import download_summary
from melora.interfaces.http.problem_json import problem_response
from melora.interfaces.http.rate_limit import RETRY_AFTER_HEADER
from melora.interfaces.http.refresh_session_rate_limit import RefreshSessionRateLimiter
from melora.interfaces.http.routes.search import (
    database_unavailable_response,
    local_track_row,
    request_id_of,
)
from melora.lastfm.love_enqueue import enqueue_love, enqueue_unlove
from melora.library.followed_artist_store import (
    DEFAULT_FOLLOWED_ARTISTS_LIMIT,
    MAX_FOLLOWED_ARTISTS_LIMIT,
    FollowedArtist,
    count_followed_artists,
    followed_at_of_artist,
    list_followed_artists,
    put_follow,
)
from melora.library.like_store import (
    DEFAULT_LIKED_LIMIT,
    MAX_LIKED_LIMIT,
    LikedTrack,
    count_liked_tracks,
    list_all_liked_track_ids,
    delete_like,
    liked_among,
    list_liked_tracks,
    load_user_states,
    put_like,
)
from melora.library.models import TrackUserState
from melora.library.playlist_store import count_live_playlists
from melora.library.saved_album_store import (
    DEFAULT_SAVED_ALBUMS_LIMIT,
    MAX_SAVED_ALBUMS_LIMIT,
    SavedAlbum,
    count_saved_albums,
    delete_saved_album,
    list_saved_albums,
    put_saved_album,
)
from melora.platform.errors import DatabaseUnavailableError
from melora.platform.live_track import lock_live_track_id
from melora.platform.pagination import InvalidCursorError, encode_cursor
from melora.platform.timestamps import format_contract_timestamp

logger = logging.getLogger(__name__)

LIBRARY_PATH = "/api/v1/me/library"
#: Las escrituras de la biblioteca no llevan cuerpo: cualquier byte es un 413.
LIBRARY_WRITE_BODY_LIMIT_BYTES = 0
_SUMMARY_PATH = LIBRARY_PATH + "/summary"
_TRACKS_PATH = LIBRARY_PATH + "/tracks"
_ALBUMS_PATH = LIBRARY_PATH + "/albums"
_ARTISTS_PATH = LIBRARY_PATH + "/artists"
_CONTAINS_PATH = _TRACKS_PATH + "/contains"
#: `contains` pregunta por los corazones de una pantalla, no por la biblioteca.
MAX_CONTAINS_IDS = 50
#: Prefijo del `item_id` de Liked: la clave primaria hace imposible repetir una
#: pista, pero ADR-0011 §10.1 prohíbe `item_id == track_id` (§2.2.2).
LIKED_ITEM_ID_PREFIX = "liked-"

# Ausente o mal formado: el 422 `validation_error` común.
EntityIdQuery = Annotated[UUID, Query(alias="id")]


def _invalid_query_response(request_id: str | None, detail: str) -> JSONResponse:
    return problem_response(
        status_code=422,
        title="Solicitud no válida",
        code="validation_error",
        detail=detail,
        request_id=request_id,
    )


def parse_contains_ids(raw: str) -> list[UUID] | None:
    """Los ids de `?ids=a,b`; `None` si no son 1-50 UUID distintos y bien formados."""
    parts = raw.split(",")
    if not 1 <= len(parts) <= MAX_CONTAINS_IDS:
        return None
    try:
        ids = [UUID(part) for part in parts]
    except ValueError:
        return None
    return ids if len(set(ids)) == len(ids) else None


def liked_tracks_body(
    page: list[LikedTrack],
    next_cursor: str | None,
    metadata: dict[UUID, LocalTrackMetadata],
    projections: dict[UUID, TrackProjection],
    permissions: frozenset[Permission],
    user_states: dict[UUID, TrackUserState],
    bulk_info: ListBulkInfo,
    all_liked_track_ids: list[UUID],
    artwork: RequestArtwork | None = None,
) -> dict[str, object]:
    """Sobre de Liked Songs (§2.2.2). Sin metadatos (la FK `RESTRICT` lo impide salvo carrera) se omite."""
    items: list[dict[str, object]] = []
    for liked in page:
        track = metadata.get(liked.track_id)
        if track is None:
            continue
        projection = projections[liked.track_id]
        items.append(
            {
                "added_at": format_contract_timestamp(liked.liked_at),
                "row": local_track_row(
                    track,
                    availability=projection.availability,
                    audio=projection.audio,
                    permissions=permissions,
                    item_id=LIKED_ITEM_ID_PREFIX + str(liked.track_id),
                    # Ordinal 1-based dentro de la página: no es identidad (§2.2.2).
                    position=len(items) + 1,
                    # Indexado, no `.get`: una pista sin estado debe fallar, no emitir `false`.
                    user_state=user_states[liked.track_id],
                    has_own_active_job=projection.has_own_active_job,
                    can_reprioritize_own=projection.can_reprioritize_own,
                    download_progress=projection.download_progress,
                    artwork=artwork,
                ),
            }
        )
    return {
        "track_list": {
            "kind": "liked_songs",
            "id": None,
            "supports_bulk_download": True,
            "revision": None,
        },
        "active_bulk": bulk_info.active_bulk,
        # De toda la lista Liked, no de la página: el cliente decide «Download all»
        # y cuenta «N canciones sin descargar» con este resumen. `projections`
        # cubre todas las pistas likeadas.
        "download_summary": download_summary(
            [projections[track_id].availability for track_id in all_liked_track_ids],
            cancelled=bulk_info.count_cancelled(
                (track_id, None, projections[track_id].availability)
                for track_id in all_liked_track_ids
            ),
        ),
        "items": items,
        "next_cursor": next_cursor,
    }


def saved_albums_body(
    page: list[SavedAlbum],
    next_cursor: str | None,
    cards: dict[UUID, AlbumWithPrimaryArtist],
    artwork: RequestArtwork | None = None,
    browse_ids: dict[UUID, str] | None = None,
) -> dict[str, object]:
    """Sobre de álbumes guardados (§2.2.2). Sin metadatos (la FK `RESTRICT` lo impide salvo carrera) se omite.

    `browse_id` (aditivo, D-257): sólo en los álbumes que son copia de uno externo; en el resto
    la clave **no se emite** (el cliente instalado ignora claves desconocidas, y así `null` no
    se confunde con un valor).
    """
    items: list[dict[str, object]] = []
    for saved in page:
        card = cards.get(saved.album_id)
        if card is None:
            continue
        release_date = card.album.release_date
        album: dict[str, object] = {
            "id": str(card.album.id),
            "title": card.album.title,
            "release_date": release_date.isoformat() if release_date else None,
            "release_type": card.album.release_type,
            "total_tracks": card.album.total_tracks,
            "artwork": None if artwork is None else artwork.album_artwork(saved.album_id),
            "primary_artist": {"id": str(card.artist_id), "name": card.artist_name},
        }
        if browse_ids is not None and saved.album_id in browse_ids:
            album["browse_id"] = browse_ids[saved.album_id]
        items.append({"saved_at": format_contract_timestamp(saved.saved_at), "album": album})
    return {"items": items, "next_cursor": next_cursor}


def followed_artists_body(
    page: list[FollowedArtist],
    next_cursor: str | None,
    artists: dict[UUID, ArtistSummary],
    artwork: RequestArtwork | None = None,
) -> dict[str, object]:
    """Sobre de artistas seguidos (§2.2.2). Sin metadatos (FK `RESTRICT`) se omite."""
    items: list[dict[str, object]] = []
    for followed in page:
        artist = artists.get(followed.artist_id)
        if artist is None:
            continue
        items.append(
            {
                "followed_at": format_contract_timestamp(followed.followed_at),
                "artist": {
                    "id": str(artist.id),
                    "name": artist.name,
                    "artwork": None if artwork is None else artwork.artist_artwork(artist.id),
                },
                "album_count": followed.album_count,
            }
        )
    return {"items": items, "next_cursor": next_cursor}


def _not_found_response(request_id: str | None, code: str, detail: str) -> JSONResponse:
    return problem_response(
        status_code=404,
        title="No encontrada",
        code=code,
        detail=detail,
        request_id=request_id,
    )


def _track_not_found_response(request_id: str | None) -> JSONResponse:
    return _not_found_response(request_id, "library.track_not_found", "La pista no existe.")


def _album_not_found_response(request_id: str | None) -> JSONResponse:
    return _not_found_response(request_id, "library.album_not_found", "El álbum no existe.")


def _artist_not_found_response(request_id: str | None) -> JSONResponse:
    return _not_found_response(request_id, "library.artist_not_found", "El artista no existe.")


def _rate_limited_response(request_id: str | None, retry_after_s: int) -> JSONResponse:
    response = problem_response(
        status_code=429,
        title="Demasiadas peticiones",
        code="rate_limited",
        detail="Demasiados cambios en tu biblioteca. Inténtalo de nuevo en un momento.",
        request_id=request_id,
        retry_after_s=retry_after_s,
    )
    response.headers[RETRY_AFTER_HEADER] = str(retry_after_s)
    return response


def build_library_router(
    engine: AsyncEngine,
    write_rate_limiter: RefreshSessionRateLimiter,
    permission_store: PermissionStore,
    *,
    artwork: ArtworkServing | None = None,
) -> APIRouter:
    """`artwork` (M27 S8b): sin él las carátulas siguen a `null`."""
    router = APIRouter()

    async def load_artwork(
        session: AuthenticatedSession,
        *,
        track_ids: list[UUID] | None = None,
        album_ids: list[UUID] | None = None,
        artist_ids: list[UUID] | None = None,
    ) -> RequestArtwork | None:
        if artwork is None:
            return None
        return await artwork.load(
            session,
            track_ids=track_ids or (),
            album_ids=album_ids or (),
            artist_ids=artist_ids or (),
        )

    def _throttled(session: AuthenticatedSession, request_id: str | None) -> JSONResponse | None:
        allowed, retry_after_s = write_rate_limiter.hit(str(session.user_id))
        return None if allowed else _rate_limited_response(request_id, retry_after_s)

    @router.get(_SUMMARY_PATH, include_in_schema=False, **requires_session_only())
    async def get_library_summary(
        request: Request,
        session: AuthenticatedSession = Depends(require_session),
    ) -> JSONResponse:
        request_id = request_id_of(request)
        try:
            async with engine.connect() as connection:
                # Los contadores son de las relaciones, no de lo visible hoy: una
                # pista likeada sin audio o que dejó de verse sigue contando (§2.2.1).
                content = {
                    "liked_tracks": await count_liked_tracks(connection, session.user_id),
                    "playlists": await count_live_playlists(connection, session.user_id),
                    "saved_albums": await count_saved_albums(connection, session.user_id),
                    "followed_artists": await count_followed_artists(connection, session.user_id),
                    "followed_external_artists": await count_external_follow_identities(
                        connection, session.user_id
                    ),
                }
        except (OSError, SQLAlchemyError, DatabaseUnavailableError):
            logger.error("library: base de datos no disponible (request_id=%s)", request_id)
            return database_unavailable_response(request_id)
        return JSONResponse(status_code=200, content=content)

    @router.get(_TRACKS_PATH, include_in_schema=False, **requires_session_only())
    async def get_liked_tracks(
        request: Request,
        limit: Annotated[int, Query(ge=1, le=MAX_LIKED_LIMIT)] = DEFAULT_LIKED_LIMIT,
        cursor: str | None = None,
        session: AuthenticatedSession = Depends(require_session),
    ) -> JSONResponse:
        request_id = request_id_of(request)
        try:
            async with engine.connect() as connection:
                # `limit + 1` para saber si hay otra página sin una segunda consulta.
                fetched = await list_liked_tracks(
                    connection, session.user_id, cursor=cursor, limit=limit + 1
                )
                page = fetched[:limit]
                track_ids = [liked.track_id for liked in page]
                metadata = await load_local_track_metadata(connection, track_ids)
                # Una sola proyección por lotes sobre todas las pistas likeadas: sirve
                # a las filas de la página y al resumen de toda la lista.
                all_liked_track_ids = await list_all_liked_track_ids(connection, session.user_id)
                user_states = await load_user_states(connection, session.user_id, track_ids)
            # La proyección de descargas y la versión, en una transacción nueva
            # tras cerrar la anterior (spec m19 §1.2, ADR-0027 §4).
            async with versioned_read(engine, user_id=session.user_id) as (
                versioned_connection,
                version,
            ):
                projections = await load_track_projections(
                    versioned_connection,
                    user_id=session.user_id,
                    track_ids=list(dict.fromkeys([*track_ids, *all_liked_track_ids])),
                    progress_cache=progress_cache_of(request),
                )
                bulk_info = await load_list_bulk_info(
                    versioned_connection, user_id=session.user_id, source=liked_source()
                )
            permissions: frozenset[Permission] = frozenset()
            if metadata:
                permissions = (
                    await permission_store.load(session.user_id, Role(session.role))
                ).permissions
            request_artwork = await load_artwork(session, track_ids=track_ids)
        except InvalidCursorError:
            return _invalid_query_response(request_id, "El cursor de paginación no es válido.")
        except UnknownUserError:
            logger.warning("library: la cuenta ya no existe (request_id=%s)", request_id)
            return problem_response(
                status_code=401,
                title="No autenticado",
                code="auth.session_revoked",
                detail="La sesión ha terminado.",
                request_id=request_id,
            )
        except (OSError, SQLAlchemyError, DatabaseUnavailableError):
            logger.error("library: base de datos no disponible (request_id=%s)", request_id)
            return database_unavailable_response(request_id)

        next_cursor = (
            encode_cursor(page[-1].liked_at, page[-1].track_id) if len(fetched) > limit else None
        )
        body = liked_tracks_body(
            page,
            next_cursor,
            metadata,
            projections,
            permissions,
            user_states,
            bulk_info,
            all_liked_track_ids,
            request_artwork,
        )
        return JSONResponse(
            status_code=200,
            content={"version": version, **body},
            background=touch_task_of(artwork, request_artwork),
        )

    @router.get(_CONTAINS_PATH, include_in_schema=False, **requires_session_only())
    async def get_tracks_contains(
        request: Request,
        ids: str,
        session: AuthenticatedSession = Depends(require_session),
    ) -> JSONResponse:
        request_id = request_id_of(request)
        track_ids = parse_contains_ids(ids)
        if track_ids is None:
            return _invalid_query_response(
                request_id,
                f"`ids` debe ser de 1 a {MAX_CONTAINS_IDS} UUID distintos separados por comas.",
            )
        try:
            async with engine.connect() as connection:
                # Solo `track_like` del solicitante, sin visibilidad (§2.2.3).
                # R1 (m24d-merge §2.6): se pregunta por las vigentes, pero se responde con las
                # claves pedidas; el cliente instalado descarta las que no pidió.
                live_ids = await resolve_live_track_ids(connection, track_ids)
                liked = await liked_among(connection, session.user_id, list(set(live_ids.values())))
        except (OSError, SQLAlchemyError, DatabaseUnavailableError):
            logger.error("library: base de datos no disponible (request_id=%s)", request_id)
            return database_unavailable_response(request_id)
        return JSONResponse(
            status_code=200,
            content={"liked": {str(track_id): live_ids[track_id] in liked for track_id in track_ids}},
        )

    @router.put(
        _TRACKS_PATH,
        include_in_schema=False,
        **requires_permission(Permission.LIBRARY_MANAGE_OWN),
    )
    async def put_track_like(
        request: Request,
        track_id: EntityIdQuery,
        session: AuthenticatedSession = Depends(require_session),
    ) -> JSONResponse:
        request_id = request_id_of(request)
        if (throttled := _throttled(session, request_id)) is not None:
            return throttled
        try:
            async with engine.begin() as connection:
                # Con bloqueo (M24d §4.6): sustituye a la resolución del borde, que no esperaba al merge.
                track_id = await lock_live_track_id(connection, track_id)
                # Antes de escribir: la FK lanzaría `IntegrityError` con una pista inexistente.
                if not await is_track_addable_by_user(
                    connection, session.user_id, track_id
                ):
                    return _track_not_found_response(request_id)
                liked_at, changed = await put_like(connection, session.user_id, track_id)
                if changed:
                    await enqueue_love(connection, session.user_id, track_id)
        except (OSError, SQLAlchemyError, DatabaseUnavailableError):
            logger.error("library: base de datos no disponible (request_id=%s)", request_id)
            return database_unavailable_response(request_id)
        return JSONResponse(
            status_code=200, content={"liked_at": format_contract_timestamp(liked_at)}
        )

    @router.delete(
        _TRACKS_PATH,
        include_in_schema=False,
        **requires_permission(Permission.LIBRARY_MANAGE_OWN),
    )
    async def delete_track_like(
        request: Request,
        track_id: EntityIdQuery,
        session: AuthenticatedSession = Depends(require_session),
    ) -> Response:
        request_id = request_id_of(request)
        if (throttled := _throttled(session, request_id)) is not None:
            return throttled
        try:
            async with engine.begin() as connection:
                # Con bloqueo (M24d §4.6): sin él, el `DELETE` sobre A no quita nada y el `204` miente.
                track_id = await lock_live_track_id(connection, track_id)
                if await delete_like(connection, session.user_id, track_id):
                    await enqueue_unlove(connection, session.user_id, track_id)
        except (OSError, SQLAlchemyError, DatabaseUnavailableError):
            logger.error("library: base de datos no disponible (request_id=%s)", request_id)
            return database_unavailable_response(request_id)
        return Response(status_code=204)

    @router.get(_ALBUMS_PATH, include_in_schema=False, **requires_session_only())
    async def get_saved_albums(
        request: Request,
        limit: Annotated[int, Query(ge=1, le=MAX_SAVED_ALBUMS_LIMIT)] = DEFAULT_SAVED_ALBUMS_LIMIT,
        cursor: str | None = None,
        session: AuthenticatedSession = Depends(require_session),
    ) -> JSONResponse:
        request_id = request_id_of(request)
        try:
            async with engine.connect() as connection:
                fetched = await list_saved_albums(
                    connection, session.user_id, cursor=cursor, limit=limit + 1
                )
                page = fetched[:limit]
                # Sin filtro de visibilidad: un álbum guardado sigue en la lista (§2.2.2).
                cards = await load_albums_with_primary_artist(
                    connection, [saved.album_id for saved in page]
                )
                browse_ids = await browse_ids_by_album_id(
                    connection, [saved.album_id for saved in page]
                )
            request_artwork = await load_artwork(
                session, album_ids=[saved.album_id for saved in page]
            )
        except InvalidCursorError:
            return _invalid_query_response(request_id, "El cursor de paginación no es válido.")
        except (OSError, SQLAlchemyError, DatabaseUnavailableError):
            logger.error("library: base de datos no disponible (request_id=%s)", request_id)
            return database_unavailable_response(request_id)
        next_cursor = (
            encode_cursor(page[-1].saved_at, page[-1].album_id) if len(fetched) > limit else None
        )
        return JSONResponse(
            status_code=200,
            content=saved_albums_body(page, next_cursor, cards, request_artwork, browse_ids),
            background=touch_task_of(artwork, request_artwork),
        )

    @router.get(_ARTISTS_PATH, include_in_schema=False, **requires_session_only())
    async def get_followed_artists(
        request: Request,
        limit: Annotated[
            int, Query(ge=1, le=MAX_FOLLOWED_ARTISTS_LIMIT)
        ] = DEFAULT_FOLLOWED_ARTISTS_LIMIT,
        cursor: str | None = None,
        session: AuthenticatedSession = Depends(require_session),
    ) -> JSONResponse:
        request_id = request_id_of(request)
        try:
            async with engine.connect() as connection:
                fetched = await list_followed_artists(
                    connection, session.user_id, cursor=cursor, limit=limit + 1
                )
                page = fetched[:limit]
                # Sin filtro de visibilidad: un artista seguido sigue en la lista (§2.2.2).
                artists = await load_artist_summaries(
                    connection, [followed.artist_id for followed in page]
                )
            request_artwork = await load_artwork(
                session, artist_ids=[followed.artist_id for followed in page]
            )
        except InvalidCursorError:
            return _invalid_query_response(request_id, "El cursor de paginación no es válido.")
        except (OSError, SQLAlchemyError, DatabaseUnavailableError):
            logger.error("library: base de datos no disponible (request_id=%s)", request_id)
            return database_unavailable_response(request_id)
        next_cursor = (
            encode_cursor(page[-1].followed_at, page[-1].artist_id)
            if len(fetched) > limit
            else None
        )
        return JSONResponse(
            status_code=200,
            content=followed_artists_body(page, next_cursor, artists, request_artwork),
            background=touch_task_of(artwork, request_artwork),
        )

    @router.put(
        _ALBUMS_PATH,
        include_in_schema=False,
        **requires_permission(Permission.LIBRARY_MANAGE_OWN),
    )
    async def put_album(
        request: Request,
        album_id: EntityIdQuery,
        session: AuthenticatedSession = Depends(require_session),
    ) -> JSONResponse:
        request_id = request_id_of(request)
        if (throttled := _throttled(session, request_id)) is not None:
            return throttled
        try:
            async with engine.begin() as connection:
                # Guardar exige lo mismo que abrir la página del álbum: que exista (Q4).
                # `load_albums_with_primary_artist` comparte condición con
                # `_SELECT_ALBUM_SQL` (`GET /albums/{id}`); si esa gana un filtro, este
                # `PUT` debe ganarlo también.
                if album_id not in await load_albums_with_primary_artist(connection, [album_id]):
                    return _album_not_found_response(request_id)
                saved_at = await put_saved_album(connection, session.user_id, album_id)
        except (OSError, SQLAlchemyError, DatabaseUnavailableError):
            logger.error("library: base de datos no disponible (request_id=%s)", request_id)
            return database_unavailable_response(request_id)
        return JSONResponse(
            status_code=200, content={"saved_at": format_contract_timestamp(saved_at)}
        )

    @router.delete(
        _ALBUMS_PATH,
        include_in_schema=False,
        **requires_permission(Permission.LIBRARY_MANAGE_OWN),
    )
    async def delete_album(
        request: Request,
        album_id: EntityIdQuery,
        session: AuthenticatedSession = Depends(require_session),
    ) -> Response:
        request_id = request_id_of(request)
        if (throttled := _throttled(session, request_id)) is not None:
            return throttled
        try:
            async with engine.begin() as connection:
                await delete_saved_album(connection, session.user_id, album_id)
        except (OSError, SQLAlchemyError, DatabaseUnavailableError):
            logger.error("library: base de datos no disponible (request_id=%s)", request_id)
            return database_unavailable_response(request_id)
        return Response(status_code=204)

    @router.put(
        _ARTISTS_PATH,
        include_in_schema=False,
        **requires_permission(Permission.LIBRARY_MANAGE_OWN),
    )
    async def put_artist_follow(
        request: Request,
        artist_id: EntityIdQuery,
        session: AuthenticatedSession = Depends(require_session),
    ) -> JSONResponse:
        request_id = request_id_of(request)
        if (throttled := _throttled(session, request_id)) is not None:
            return throttled
        try:
            async with engine.begin() as connection:
                # S10b: esta ruta ESCRIBE y `resolve_live_artist_id` no bloquea, así que
                # queda una ventana entre resolver y escribir. S10b añadirá el hermano que
                # bloquea (`FOR KEY SHARE`, como `platform/live_track.py`) y el follow debe
                # pasar a usarlo.
                live_artist_id = await resolve_live_artist_id(connection, artist_id)
                # Un PUT sobre una relación que ya existe responde 200 con su fecha sin
                # volver a mirar la visibilidad (`m10-saves.md` §2.2, ADR-0024 §2): el
                # artista pudo dejar de verse después de seguirlo.
                followed_at = await followed_at_of_artist(
                    connection, session.user_id, live_artist_id
                )
                if followed_at is None:
                    # Seguir exige lo que tiene página para este usuario (D-193): un artista
                    # oculto responde igual que uno inexistente, como `GET /artists/{id}`.
                    if live_artist_id not in await load_visible_artist_summaries(
                        connection, [live_artist_id]
                    ):
                        return _artist_not_found_response(request_id)
                    followed_at = await put_follow(connection, session.user_id, live_artist_id)
        except DatabaseUnavailableError as error:
            # Sólo el mensaje: dice qué id cerró un ciclo de fusión.
            logger.error("library: %s (request_id=%s)", error, request_id)
            return database_unavailable_response(request_id)
        except (OSError, SQLAlchemyError):
            logger.error("library: base de datos no disponible (request_id=%s)", request_id)
            return database_unavailable_response(request_id)
        return JSONResponse(
            status_code=200, content={"followed_at": format_contract_timestamp(followed_at)}
        )

    @router.delete(
        _ARTISTS_PATH,
        include_in_schema=False,
        **requires_permission(Permission.LIBRARY_MANAGE_OWN),
    )
    async def delete_artist_follow(
        request: Request,
        artist_id: EntityIdQuery,
        session: AuthenticatedSession = Depends(require_session),
    ) -> Response:
        request_id = request_id_of(request)
        if (throttled := _throttled(session, request_id)) is not None:
            return throttled
        try:
            async with engine.begin() as connection:
                # S10b: esta ruta ESCRIBE y `resolve_live_artist_id` no bloquea. S10b
                # añadirá el hermano que bloquea (`FOR KEY SHARE`, como
                # `platform/live_track.py`) y el unfollow debe pasar a usarlo.
                live_artist_id = await resolve_live_artist_id(connection, artist_id)
                await unfollow_catalog_identity(connection, session.user_id, live_artist_id)
        except DatabaseUnavailableError as error:
            # Sólo el mensaje: dice qué id cerró un ciclo de fusión.
            logger.error("library: %s (request_id=%s)", error, request_id)
            return database_unavailable_response(request_id)
        except (OSError, SQLAlchemyError):
            logger.error("library: base de datos no disponible (request_id=%s)", request_id)
            return database_unavailable_response(request_id)
        return Response(status_code=204)

    return router
