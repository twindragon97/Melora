"""Páginas externas de álbum y artista (M7 S21 y S22, `m7-search.md` §3.1.1).

```
GET /api/v1/external/albums/{browse_id}
GET /api/v1/external/artists/{browse_id}
```

Un álbum o artista que aún no es del servidor. Solo lectura: no escriben en el
catálogo ni en la auditoría. Solo exigen sesión (`requires_session_only`).

**`browse_id`.** Es entrada no confiable que acaba en el proveedor: se valida aquí
con la regla del propio proveedor (`is_album_browse_id`, `is_artist_browse_id`) y,
fuera de forma, es 422 **sin llamar al proveedor ni gastar cupo**.

**Sin 404.** Inexistente, proveedor caído o respuesta rota son lo mismo: 200 con
`external.status = "unavailable"`, el recurso `null` y las listas vacías. Con el
límite por usuario lleno, 200 con `rate_limited`, nunca 429. El limitador es el
de la búsqueda (la misma instancia de `ExternalSearchService`).

**Pistas.** Las del álbum y las `top_tracks` del artista pasan por el filtro único
de S13 (`split_external_tracks`): las que ya son del servidor salen como fila de
pista del catálogo, el resto como fila externa, siempre en el orden del
proveedor y cada `video_id` una sola vez (`_compose_tracks`).

**Conexiones (§4.3 punto 8).** Primero el proveedor, sin conexión; después, solo
si hay pistas que cruzar, una conexión corta.

**Género (S15).** `GET /api/v1/genres/{genre}` (§3.1.3) vive aquí porque es el
mismo patrón: `genre` fuera de `GenreKey` es 422 sin proveedor ni cupo, y las
pistas pasan por `_compose_tracks`.

**Privacidad.** El `browse_id` no va a ningún registro propio y queda tapado en
la línea de acceso. El género sí puede aparecer (en la línea de acceso y en los
avisos del proveedor): son tres categorías públicas, no dato del usuario.
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine

from melora.identity.permission_store import PermissionStore, UnknownUserError
from melora.identity.permissions import Permission, Role
from melora.identity.session_validation import AuthenticatedSession
from melora.interfaces.http.authentication import require_session
from melora.interfaces.http.capability import requires_session_only
from melora.interfaces.http.external_search import (
    ExternalSearchService,
    ExternalStatus,
)
from melora.interfaces.http.external_track_filter import (
    ExternalTrackRow,
    split_external_tracks,
)
from melora.interfaces.http.local_track_metadata import load_local_track_metadata
from melora.interfaces.http.local_track_search import load_track_projections
from melora.interfaces.http.problem_json import problem_response
from melora.interfaces.http.routes.search import (
    database_unavailable_response,
    local_track_row,
    request_id_of,
)
from melora.library.like_store import load_user_states
from melora.platform.errors import DatabaseUnavailableError
from melora.providers.catalog import AlbumRef, CandidateTrack, GenreKey
from melora.providers.youtube_music import is_album_browse_id, is_artist_browse_id

logger = logging.getLogger(__name__)


def _external_track_body(track: ExternalTrackRow) -> dict[str, object]:
    return {
        "video_id": track.video_id,
        "title": track.title,
        "artists": list(track.artists),
        "album_title": track.album_title,
        "duration_ms": track.duration_ms,
        "explicit": track.explicit,
    }


def _external_album_body(album: AlbumRef) -> dict[str, object]:
    return {
        "browse_id": album.browse_id,
        "title": album.title,
        "artists": list(album.artists),
        "year": album.year,
    }


def _empty_album_body(status: ExternalStatus) -> dict[str, object]:
    return {"album": None, "tracks": [], "external": {"status": status.value}}


def _empty_artist_body(status: ExternalStatus) -> dict[str, object]:
    return {
        "artist": None,
        "top_tracks": [],
        "albums": [],
        "singles": [],
        "related": [],
        "external": {"status": status.value},
    }


async def _compose_tracks(
    engine: AsyncEngine,
    permission_store: PermissionStore,
    session: AuthenticatedSession,
    candidates: tuple[CandidateTrack, ...],
    *,
    item_id_prefix: str,
) -> list[dict[str, object]]:
    """Una conexión corta: cruza con el catálogo y compone en el orden del proveedor.

    Común a álbum y artista. Sin candidatos no abre ninguna conexión.
    """
    if not candidates:
        return []
    async with engine.connect() as connection:
        split = await split_external_tracks(
            connection, user_id=session.user_id, candidates=candidates
        )
        catalog_track_ids = [match.track_id for match in split.catalog]
        metadata = await load_local_track_metadata(connection, catalog_track_ids)
        projections = await load_track_projections(
            connection, user_id=session.user_id, track_ids=catalog_track_ids
        )
        # Una consulta por página, sólo con las pistas del catálogo: las externas no
        # tienen `user_state`.
        user_states = await load_user_states(connection, session.user_id, catalog_track_ids)

    permissions: frozenset[Permission] = frozenset()
    if metadata:
        permissions = (await permission_store.load(session.user_id, Role(session.role))).permissions

    catalog_by_video_id = {match.video_id: match.track_id for match in split.catalog}
    external_by_video_id = {row.video_id: row for row in split.external}
    rows: list[dict[str, object]] = []
    seen: set[str] = set()
    for candidate in candidates:
        video_id = candidate.video_id
        if video_id in seen:
            continue
        position = len(rows) + 1
        track_id = catalog_by_video_id.get(video_id)
        if track_id is not None:
            track = metadata.get(track_id)
            if track is None:
                continue
            projection = projections[track_id]
            rows.append(
                local_track_row(
                    track,
                    availability=projection.availability,
                    audio=projection.audio,
                    permissions=permissions,
                    item_id=f"{item_id_prefix}-{position}",
                    position=position,
                    # Indexado, no `.get`: una pista sin estado debe fallar, no emitir `false`.
                    user_state=user_states[track_id],
                )
            )
        elif video_id in external_by_video_id:
            rows.append(_external_track_body(external_by_video_id[video_id]))
        else:
            continue
        seen.add(video_id)
    return rows


async def _compose_or_problem(
    engine: AsyncEngine,
    permission_store: PermissionStore,
    session: AuthenticatedSession,
    candidates: tuple[CandidateTrack, ...],
    *,
    item_id_prefix: str,
    request_id: str | None,
) -> list[dict[str, object]] | JSONResponse:
    try:
        return await _compose_tracks(
            engine, permission_store, session, candidates, item_id_prefix=item_id_prefix
        )
    except UnknownUserError:
        logger.warning("external page: la cuenta ya no existe (request_id=%s)", request_id)
        return problem_response(
            status_code=401,
            title="No autenticado",
            code="auth.session_revoked",
            detail="La sesión ha terminado.",
            request_id=request_id,
        )
    except (OSError, SQLAlchemyError, DatabaseUnavailableError):
        # Nunca registrar la excepción aquí: `str(SQLAlchemyError)` incluye los
        # parámetros, o sea lo que el usuario pidió.
        logger.error("external page: base de datos no disponible (request_id=%s)", request_id)
        return database_unavailable_response(request_id)


def _invalid_browse_id_response(request_id: str | None, what: str) -> JSONResponse:
    return problem_response(
        status_code=422,
        title="Solicitud no válida",
        code="validation_error",
        detail=f"El identificador {what} no tiene un formato válido.",
        request_id=request_id,
    )


def build_external_pages_router(
    engine: AsyncEngine,
    permission_store: PermissionStore,
    external_search: ExternalSearchService,
) -> APIRouter:
    """`external_search` es la misma instancia que usa la búsqueda: el cupo es uno."""
    router = APIRouter()

    @router.get(
        "/api/v1/external/albums/{browse_id}",
        include_in_schema=False,
        **requires_session_only(),
    )
    async def get_external_album(
        browse_id: str,
        request: Request,
        session: AuthenticatedSession = Depends(require_session),
    ) -> JSONResponse:
        request_id = request_id_of(request)
        if not is_album_browse_id(browse_id):
            return _invalid_browse_id_response(request_id, "del álbum")

        fetched = await external_search.fetch_album(user_id=session.user_id, browse_id=browse_id)
        if fetched.album is None:
            return JSONResponse(status_code=200, content=_empty_album_body(fetched.status))

        album = fetched.album
        tracks = await _compose_or_problem(
            engine,
            permission_store,
            session,
            album.tracks,
            item_id_prefix="external-album",
            request_id=request_id,
        )
        if isinstance(tracks, JSONResponse):
            return tracks
        return JSONResponse(
            status_code=200,
            content={
                "album": {
                    "browse_id": album.browse_id,
                    "title": album.title,
                    "artists": [artist.name for artist in album.artists],
                    "year": album.year,
                },
                "tracks": tracks,
                "external": {"status": fetched.status.value},
            },
        )

    @router.get(
        "/api/v1/external/artists/{browse_id}",
        include_in_schema=False,
        **requires_session_only(),
    )
    async def get_external_artist(
        browse_id: str,
        request: Request,
        session: AuthenticatedSession = Depends(require_session),
    ) -> JSONResponse:
        request_id = request_id_of(request)
        if not is_artist_browse_id(browse_id):
            return _invalid_browse_id_response(request_id, "del artista")

        fetched = await external_search.fetch_artist(user_id=session.user_id, browse_id=browse_id)
        if fetched.artist is None:
            return JSONResponse(status_code=200, content=_empty_artist_body(fetched.status))

        artist = fetched.artist
        top_tracks = await _compose_or_problem(
            engine,
            permission_store,
            session,
            artist.top_tracks,
            item_id_prefix="external-artist",
            request_id=request_id,
        )
        if isinstance(top_tracks, JSONResponse):
            return top_tracks
        return JSONResponse(
            status_code=200,
            content={
                "artist": {
                    "browse_id": artist.browse_id,
                    "name": artist.name,
                    "monthly_listeners": artist.monthly_listeners,
                },
                "top_tracks": top_tracks,
                "albums": [_external_album_body(a) for a in artist.albums],
                "singles": [_external_album_body(a) for a in artist.singles],
                "related": [{"browse_id": r.browse_id, "name": r.name} for r in artist.related],
                "external": {"status": fetched.status.value},
            },
        )

    @router.get(
        "/api/v1/genres/{genre}",
        include_in_schema=False,
        **requires_session_only(),
    )
    async def get_genre(
        genre: str,
        request: Request,
        session: AuthenticatedSession = Depends(require_session),
    ) -> JSONResponse:
        request_id = request_id_of(request)
        try:
            genre_key = GenreKey(genre)
        except ValueError:
            return _invalid_browse_id_response(request_id, "del género")

        fetched = await external_search.fetch_genre(user_id=session.user_id, genre=genre_key)
        tracks = await _compose_or_problem(
            engine,
            permission_store,
            session,
            fetched.candidates,
            item_id_prefix=f"genre-{genre_key.value}",
            request_id=request_id,
        )
        if isinstance(tracks, JSONResponse):
            return tracks
        return JSONResponse(
            status_code=200,
            content={
                "genre": genre_key.value,
                "tracks": tracks,
                "external": {"status": fetched.status.value},
            },
        )

    return router
