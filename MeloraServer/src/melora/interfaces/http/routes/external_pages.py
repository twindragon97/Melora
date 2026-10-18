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

**Estado del usuario (S17, D-205).** La página de artista lleva `user_state`
(`is_followed`, `followed_at`) y `available_actions` (`follow_artist` con
`library.manage.own`). Seguir es por identidad: cuenta seguir este canal o el
artista del catálogo al que corresponde (`follow_identity`). Una conexión corta
**después** del proveedor, como las pistas; la página degradada no lo lleva.

**Álbum (S20').** La página de álbum lleva `user_state {is_saved, saved_at}` y
`available_actions` (`save_album` con `library.manage.own`), con la misma
mecánica; sin identidad de álbum (D-207).

**Lookup (M10 v2 S1).** `POST /api/v1/catalog/track-rows/lookup` devuelve, por
`video_id`, la fila de pista del catálogo o `null`. Solo base de datos: sin
proveedor ni cupo (sondeo del álbum externo). Misma visibilidad y misma fila que
las páginas (`compose_catalog_rows_by_video_id`).

**Género (S15).** `GET /api/v1/genres/{genre}` (§3.1.3) vive aquí porque es el
mismo patrón: `genre` fuera de `GenreKey` es 422 sin proveedor ni cupo, y las
pistas pasan por `_compose_tracks`.

**Privacidad.** El `browse_id` no va a ningún registro propio y queda tapado en
la línea de acceso. El género sí puede aparecer (en la línea de acceso y en los
avisos del proveedor): son tres categorías públicas, no dato del usuario.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, field_validator
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from melora.catalog.artist_identity import resolve_catalog_artists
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
    find_visible_catalog_tracks,
    split_external_tracks,
)
from melora.interfaces.http.artist_on_server import load_artist_on_server
from melora.interfaces.http.follow_identity import followed_at_of_identity
from melora.interfaces.http.local_track_metadata import (
    LocalTrackMetadata,
    load_local_track_metadata,
)
from melora.interfaces.http.local_track_search import TrackProjection, load_track_projections
from melora.interfaces.http.problem_json import problem_response
from melora.interfaces.http.routes.catalog import album_summary_body
from melora.interfaces.http.routes.search import (
    database_unavailable_response,
    local_track_row,
    request_id_of,
)
from melora.library.followed_external_artist_store import followed_at_of_external_artist
from melora.library.like_store import load_user_states
from melora.library.models import TrackUserState
from melora.library.saved_external_album_store import saved_at_of_external_album
from melora.platform.errors import DatabaseUnavailableError
from melora.platform.timestamps import format_contract_timestamp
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


@dataclass(frozen=True, slots=True)
class _CatalogRowInputs:
    """Lo que hace falta para pintar filas de pista del catálogo, ya leído."""

    metadata: dict[UUID, LocalTrackMetadata]
    projections: dict[UUID, TrackProjection]
    user_states: dict[UUID, TrackUserState]


async def _load_catalog_row_inputs(
    connection: AsyncConnection, session: AuthenticatedSession, track_ids: list[UUID]
) -> _CatalogRowInputs:
    metadata = await load_local_track_metadata(connection, track_ids)
    projections = await load_track_projections(
        connection, user_id=session.user_id, track_ids=track_ids
    )
    # Una consulta por página, sólo con las pistas del catálogo: las externas no
    # tienen `user_state`.
    user_states = await load_user_states(connection, session.user_id, track_ids)
    return _CatalogRowInputs(metadata, projections, user_states)


async def _row_permissions(
    permission_store: PermissionStore, session: AuthenticatedSession, inputs: _CatalogRowInputs
) -> frozenset[Permission]:
    if not inputs.metadata:
        return frozenset()
    return (await permission_store.load(session.user_id, Role(session.role))).permissions


def _catalog_row(
    inputs: _CatalogRowInputs,
    permissions: frozenset[Permission],
    track_id: UUID,
    *,
    item_id: str,
    position: int,
    video_id: str | None,
) -> dict[str, object] | None:
    """La fila de pista del catálogo, única para páginas externas y para el lookup.

    Añade `video_id` (aditivo) para que el cliente pueda seguir la descarga por
    `POST /catalog/track-rows/lookup`, que se indexa por vídeo. Es sólo de esta
    composición externa: `local_track_row` lo comparten playlists, historial,
    biblioteca y búsqueda, que no tienen un vídeo concreto.
    """
    track = inputs.metadata.get(track_id)
    if track is None:
        return None
    projection = inputs.projections[track_id]
    row = local_track_row(
        track,
        availability=projection.availability,
        audio=projection.audio,
        permissions=permissions,
        item_id=item_id,
        position=position,
        # Indexado, no `.get`: una pista sin estado debe fallar, no emitir `false`.
        user_state=inputs.user_states[track_id],
    )
    row["video_id"] = video_id
    return row


async def compose_catalog_rows_by_video_id(
    engine: AsyncEngine,
    permission_store: PermissionStore,
    session: AuthenticatedSession,
    video_ids: Sequence[str],
    *,
    item_id_prefix: str,
) -> dict[str, dict[str, object] | None]:
    """`video_id` -> fila de pista del catálogo, o `None` si no es visible para el usuario.

    Sólo base de datos: sin proveedor ni cupo. Usa la misma visibilidad
    (`find_visible_catalog_tracks`) y la misma fila (`_catalog_row`) que las
    páginas externas. La posición es la del `video_id` en la petición.
    """
    async with engine.connect() as connection:
        track_by_video_id = await find_visible_catalog_tracks(
            connection, user_id=session.user_id, video_ids=video_ids
        )
        catalog = await _load_catalog_row_inputs(
            connection, session, list(track_by_video_id.values())
        )
    permissions = await _row_permissions(permission_store, session, catalog)

    rows: dict[str, dict[str, object] | None] = {}
    for position, video_id in enumerate(video_ids, start=1):
        track_id = track_by_video_id.get(video_id)
        rows[video_id] = (
            None
            if track_id is None
            else _catalog_row(
                catalog,
                permissions,
                track_id,
                item_id=f"{item_id_prefix}-{position}",
                position=position,
                video_id=video_id,
            )
        )
    return rows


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
        catalog = await _load_catalog_row_inputs(
            connection, session, [match.track_id for match in split.catalog]
        )
    permissions = await _row_permissions(permission_store, session, catalog)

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
            row = _catalog_row(
                catalog,
                permissions,
                track_id,
                item_id=f"{item_id_prefix}-{position}",
                position=position,
                video_id=video_id,
            )
            if row is None:
                continue
            rows.append(row)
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


async def _artist_user_state(
    engine: AsyncEngine,
    permission_store: PermissionStore,
    session: AuthenticatedSession,
    browse_id: str,
) -> tuple[dict[str, object], list[str], dict[str, object]]:
    """`user_state`, `available_actions` y `on_your_server` de la página externa del artista.

    D-205 para lo primero. `on_your_server` (M10 v2 S4) va siempre: vacío y con total 0
    si el canal no es de ningún artista del catálogo o no hay nada visible. Todo en la
    misma conexión corta, tras el proveedor; las filas pasan por `_catalog_row`, la
    misma de las demás páginas.
    """
    async with engine.connect() as connection:
        external_at = await followed_at_of_external_artist(connection, session.user_id, browse_id)
        catalog_artist_id = (await resolve_catalog_artists(connection, [browse_id])).get(browse_id)
        catalog_at = (
            await followed_at_of_identity(connection, session.user_id, catalog_artist_id)
            if catalog_artist_id is not None
            else None
        )
        found = await load_artist_on_server(
            connection,
            user_id=session.user_id,
            artist_ids=[] if catalog_artist_id is None else [catalog_artist_id],
        )
        catalog = await _load_catalog_row_inputs(connection, session, found.track_ids)
    followed_dates = [date for date in (external_at, catalog_at) if date is not None]
    followed_at = min(followed_dates) if followed_dates else None
    permissions = (await permission_store.load(session.user_id, Role(session.role))).permissions
    user_state: dict[str, object] = {
        "is_followed": followed_at is not None,
        "followed_at": format_contract_timestamp(followed_at) if followed_at is not None else None,
    }
    actions = ["follow_artist"] if Permission.LIBRARY_MANAGE_OWN in permissions else []
    row_permissions = await _row_permissions(permission_store, session, catalog)
    rows = [
        _catalog_row(
            catalog,
            row_permissions,
            track_id,
            item_id=f"external-artist-on-server-{position}",
            position=position,
            video_id=found.video_ids.get(track_id),
        )
        for position, track_id in enumerate(found.track_ids, start=1)
    ]
    on_your_server: dict[str, object] = {
        "tracks": [row for row in rows if row is not None],
        "albums": [album_summary_body(album) for album in found.albums],
        "total_tracks": found.total_tracks,
    }
    return user_state, actions, on_your_server


async def _album_user_state(
    engine: AsyncEngine,
    permission_store: PermissionStore,
    session: AuthenticatedSession,
    browse_id: str,
) -> tuple[dict[str, object], list[str]]:
    """`user_state` y `available_actions` de la página externa del álbum (D-207).

    Sin identidad de álbum: sólo importa si el usuario guardó este `browse_id`.
    """
    async with engine.connect() as connection:
        saved_at = await saved_at_of_external_album(connection, session.user_id, browse_id)
    permissions = (await permission_store.load(session.user_id, Role(session.role))).permissions
    user_state: dict[str, object] = {
        "is_saved": saved_at is not None,
        "saved_at": format_contract_timestamp(saved_at) if saved_at is not None else None,
    }
    actions = ["save_album"] if Permission.LIBRARY_MANAGE_OWN in permissions else []
    return user_state, actions


async def _user_state_or_problem(
    load_state: Callable[[], Awaitable[tuple[dict[str, object], list[str]]]],
    request_id: str | None,
) -> tuple[dict[str, object], list[str]] | JSONResponse:
    return await _lookup_or_problem(load_state, request_id)


async def _lookup_or_problem[T](
    load: Callable[[], Awaitable[T]], request_id: str | None
) -> T | JSONResponse:
    """Ejecuta una lectura de base de datos y traduce sus dos fallos a problem+json."""
    try:
        return await load()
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
        logger.error("external page: base de datos no disponible (request_id=%s)", request_id)
        return database_unavailable_response(request_id)


#: Mismo patrón que `routes/matching.py` y `routes/search_result_download.py`.
_VIDEO_ID_PATTERN = r"^[A-Za-z0-9_-]{11}$"
MAX_LOOKUP_VIDEO_IDS = 200


class TrackRowsLookupBody(BaseModel):
    model_config = {"extra": "forbid"}

    video_ids: list[Annotated[str, Field(pattern=_VIDEO_ID_PATTERN)]] = Field(
        min_length=1, max_length=MAX_LOOKUP_VIDEO_IDS
    )

    @field_validator("video_ids")
    @classmethod
    def _distinct(cls, value: list[str]) -> list[str]:
        if len(set(value)) != len(value):
            raise ValueError("video_ids no admite repetidos")
        return value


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
        state = await _user_state_or_problem(
            lambda: _album_user_state(engine, permission_store, session, browse_id), request_id
        )
        if isinstance(state, JSONResponse):
            return state
        user_state, actions = state
        return JSONResponse(
            status_code=200,
            content={
                "user_state": user_state,
                "available_actions": actions,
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
        state = await _lookup_or_problem(
            lambda: _artist_user_state(engine, permission_store, session, browse_id), request_id
        )
        if isinstance(state, JSONResponse):
            return state
        user_state, actions, on_your_server = state
        return JSONResponse(
            status_code=200,
            content={
                "user_state": user_state,
                "available_actions": actions,
                "on_your_server": on_your_server,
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

    @router.post(
        "/api/v1/catalog/track-rows/lookup",
        include_in_schema=False,
        **requires_session_only(),
    )
    async def lookup_track_rows(
        body: TrackRowsLookupBody,
        request: Request,
        session: AuthenticatedSession = Depends(require_session),
    ) -> JSONResponse:
        request_id = request_id_of(request)
        rows = await _lookup_or_problem(
            lambda: compose_catalog_rows_by_video_id(
                engine,
                permission_store,
                session,
                body.video_ids,
                item_id_prefix="track-lookup",
            ),
            request_id,
        )
        if isinstance(rows, JSONResponse):
            return rows
        return JSONResponse(status_code=200, content={"rows": rows})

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
