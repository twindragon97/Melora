"""Escrituras de la biblioteca propia (M10 S5, `m10-saves.md` §2.2 y §2.2.3).

`PUT` y `DELETE /api/v1/me/library/tracks?id=<uuid>`. El `user_id` sale de la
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
from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.responses import JSONResponse
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine

from melora.identity.permissions import Permission
from melora.identity.session_validation import AuthenticatedSession
from melora.interfaces.http.authentication import require_session
from melora.interfaces.http.capability import requires_permission
from melora.interfaces.http.listen_visibility import is_track_addable_by_user
from melora.interfaces.http.problem_json import problem_response
from melora.interfaces.http.rate_limit import RETRY_AFTER_HEADER
from melora.interfaces.http.refresh_session_rate_limit import RefreshSessionRateLimiter
from melora.interfaces.http.routes.search import database_unavailable_response, request_id_of
from melora.library.like_store import delete_like, put_like
from melora.platform.errors import DatabaseUnavailableError

logger = logging.getLogger(__name__)

LIBRARY_PATH = "/api/v1/me/library"
#: Las escrituras de la biblioteca no llevan cuerpo: cualquier byte es un 413.
LIBRARY_WRITE_BODY_LIMIT_BYTES = 0
_TRACKS_PATH = LIBRARY_PATH + "/tracks"

# Ausente o mal formado: el 422 `validation_error` común.
TrackIdQuery = Annotated[UUID, Query(alias="id")]


def _timestamp(value: datetime) -> str:
    return value.isoformat()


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
    engine: AsyncEngine, write_rate_limiter: RefreshSessionRateLimiter
) -> APIRouter:
    router = APIRouter()

    def _throttled(session: AuthenticatedSession, request_id: str | None) -> JSONResponse | None:
        allowed, retry_after_s = write_rate_limiter.hit(str(session.user_id))
        return None if allowed else _rate_limited_response(request_id, retry_after_s)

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
