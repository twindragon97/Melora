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
`RequestBodyLimitMiddleware` rechaza con 413 uno no vacío antes de leerlo.

Idempotentes: dar like dos veces responde 200 con la fecha **original** y quitar
uno ausente responde 204. Quién puede recibir like lo decide
`is_track_addable_by_user` (D-186: sin audio sí; D-188: externas nunca), que
incluye «ya likeada por ti»; así un `PUT` sobre un like que ya existe no se
rechaza porque la pista haya dejado de verse. Inexistente y no añadible dan el
mismo 404, sin oráculo. `DELETE` nunca comprueba visibilidad.

Privacidad: un like es dato privado (sin `audit_event`), y ningún registro lleva
el id de la pista junto al usuario.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.responses import JSONResponse
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine

from melora.identity.permission_store import PermissionStore, UnknownUserError
from melora.identity.permissions import Permission, Role
from melora.identity.session_validation import AuthenticatedSession
from melora.interfaces.http.authentication import require_session
from melora.interfaces.http.capability import requires_permission, requires_session_only
from melora.interfaces.http.listen_visibility import is_track_addable_by_user
from melora.interfaces.http.local_track_metadata import (
    LocalTrackMetadata,
    load_local_track_metadata,
)
from melora.interfaces.http.local_track_search import TrackProjection, load_track_projections
from melora.interfaces.http.problem_json import problem_response
from melora.interfaces.http.rate_limit import RETRY_AFTER_HEADER
from melora.interfaces.http.refresh_session_rate_limit import RefreshSessionRateLimiter
from melora.interfaces.http.routes.search import (
    database_unavailable_response,
    local_track_row,
    request_id_of,
)
from melora.library.like_store import (
    DEFAULT_LIKED_LIMIT,
    MAX_LIKED_LIMIT,
    LikedTrack,
    delete_like,
    liked_among,
    list_liked_tracks,
    load_user_states,
    put_like,
)
from melora.library.models import TrackUserState
from melora.platform.errors import DatabaseUnavailableError
from melora.platform.pagination import InvalidCursorError, encode_cursor

logger = logging.getLogger(__name__)

LIBRARY_PATH = "/api/v1/me/library"
#: Las escrituras de la biblioteca no llevan cuerpo: cualquier byte es un 413.
LIBRARY_WRITE_BODY_LIMIT_BYTES = 0
_TRACKS_PATH = LIBRARY_PATH + "/tracks"
_CONTAINS_PATH = _TRACKS_PATH + "/contains"
#: `contains` pregunta por los corazones de una pantalla, no por la biblioteca.
MAX_CONTAINS_IDS = 50
#: Prefijo del `item_id` de Liked: la clave primaria hace imposible repetir una
#: pista, pero ADR-0011 §10.1 prohíbe `item_id == track_id` (§2.2.2).
LIKED_ITEM_ID_PREFIX = "liked-"

# Ausente o mal formado: el 422 `validation_error` común.
TrackIdQuery = Annotated[UUID, Query(alias="id")]


def _timestamp(value: datetime) -> str:
    # El mismo formato que `history` y `playlists`.
    return value.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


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
                "added_at": _timestamp(liked.liked_at),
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
                ),
            }
        )
    return {
        "track_list": {
            "kind": "liked_songs",
            "id": None,
            "supports_bulk_download": False,
            "revision": None,
        },
        "items": items,
        "next_cursor": next_cursor,
    }


def _track_not_found_response(request_id: str | None) -> JSONResponse:
    return problem_response(
        status_code=404,
        title="No encontrada",
        code="library.track_not_found",
        detail="La pista no existe.",
        request_id=request_id,
    )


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
) -> APIRouter:
    router = APIRouter()

    def _throttled(session: AuthenticatedSession, request_id: str | None) -> JSONResponse | None:
        allowed, retry_after_s = write_rate_limiter.hit(str(session.user_id))
        return None if allowed else _rate_limited_response(request_id, retry_after_s)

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
                projections = await load_track_projections(
                    connection, user_id=session.user_id, track_ids=track_ids
                )
                user_states = await load_user_states(connection, session.user_id, track_ids)
            permissions: frozenset[Permission] = frozenset()
            if metadata:
                permissions = (
                    await permission_store.load(session.user_id, Role(session.role))
                ).permissions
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
        body = liked_tracks_body(page, next_cursor, metadata, projections, permissions, user_states)
        return JSONResponse(status_code=200, content=body)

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
                liked = await liked_among(connection, session.user_id, track_ids)
        except (OSError, SQLAlchemyError, DatabaseUnavailableError):
            logger.error("library: base de datos no disponible (request_id=%s)", request_id)
            return database_unavailable_response(request_id)
        return JSONResponse(
            status_code=200,
            content={"liked": {str(track_id): track_id in liked for track_id in track_ids}},
        )

    @router.put(
        _TRACKS_PATH,
        include_in_schema=False,
        **requires_permission(Permission.LIBRARY_MANAGE_OWN),
    )
    async def put_track_like(
        request: Request,
        track_id: TrackIdQuery,
        session: AuthenticatedSession = Depends(require_session),
    ) -> JSONResponse:
        request_id = request_id_of(request)
        if (throttled := _throttled(session, request_id)) is not None:
            return throttled
        try:
            async with engine.begin() as connection:
                # Antes de escribir: la FK lanzaría `IntegrityError` con una pista inexistente.
                if not await is_track_addable_by_user(
                    connection, session.user_id, track_id
                ):
                    return _track_not_found_response(request_id)
                liked_at = await put_like(connection, session.user_id, track_id)
        except (OSError, SQLAlchemyError, DatabaseUnavailableError):
            logger.error("library: base de datos no disponible (request_id=%s)", request_id)
            return database_unavailable_response(request_id)
        return JSONResponse(status_code=200, content={"liked_at": _timestamp(liked_at)})

    @router.delete(
        _TRACKS_PATH,
        include_in_schema=False,
        **requires_permission(Permission.LIBRARY_MANAGE_OWN),
    )
    async def delete_track_like(
        request: Request,
        track_id: TrackIdQuery,
        session: AuthenticatedSession = Depends(require_session),
    ) -> Response:
        request_id = request_id_of(request)
        if (throttled := _throttled(session, request_id)) is not None:
            return throttled
        try:
            async with engine.begin() as connection:
                await delete_like(connection, session.user_id, track_id)
        except (OSError, SQLAlchemyError, DatabaseUnavailableError):
            logger.error("library: base de datos no disponible (request_id=%s)", request_id)
            return database_unavailable_response(request_id)
        return Response(status_code=204)

    return router
