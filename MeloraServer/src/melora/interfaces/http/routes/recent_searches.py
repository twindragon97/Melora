"""`/api/v1/me/recent-searches` (M7 S19, `m7-search.md` §3.1.2, D-148).

Solo sesión de usuario: cada operación usa el `user_id` de la sesión, nunca uno
del cuerpo o de la URL. Todo el acceso a datos es `search.recent_store`; la ruta
no tiene SQL.

**Privacidad.** `query` viaja en el cuerpo, así que ningún registro lo lleva,
ni siquiera el de errores; el `ValueError` del almacén tampoco lo cita.

**`DELETE /{id}`.** Un `id` que no es UUID da 422 (error de forma, no revela
nada sobre qué existe); uno bien formado da 204 exista o no, sea tuyo o ajeno.
"""

from __future__ import annotations

import logging
from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine

from melora.identity.session_validation import AuthenticatedSession
from melora.interfaces.http.authentication import require_session
from melora.interfaces.http.capability import requires_session_only
from melora.interfaces.http.problem_json import problem_response
from melora.interfaces.http.routes.search import (
    MAX_QUERY_LENGTH,
    database_unavailable_response,
    request_id_of,
)
from melora.platform.errors import DatabaseUnavailableError
from melora.search.query_text import is_acceptable_search_text
from melora.search.recent_store import (
    RecentSearch,
    clear_recent,
    list_recent,
    record_recent,
    remove_recent,
)

logger = logging.getLogger(__name__)

_PATH = "/api/v1/me/recent-searches"


class RecordRecentBody(BaseModel):
    model_config = {"extra": "forbid"}

    query: str


def _items_response(items: list[RecentSearch]) -> JSONResponse:
    return JSONResponse(
        status_code=200,
        content={"items": [{"id": str(item.id), "query": item.query} for item in items]},
    )


def build_recent_searches_router(engine: AsyncEngine) -> APIRouter:
    router = APIRouter()

    @router.get(_PATH, include_in_schema=False, **requires_session_only())
    async def get_recent(
        request: Request, session: AuthenticatedSession = Depends(require_session)
    ) -> JSONResponse:
        try:
            async with engine.connect() as connection:
                items = await list_recent(connection, session.user_id)
        except (OSError, SQLAlchemyError, DatabaseUnavailableError):
            return _unavailable(request)
        return _items_response(items)

    @router.post(_PATH, include_in_schema=False, **requires_session_only())
    async def post_recent(
        request: Request,
        body: RecordRecentBody,
        session: AuthenticatedSession = Depends(require_session),
    ) -> JSONResponse:
        query = body.query.strip()
        if not 1 <= len(query) <= MAX_QUERY_LENGTH or not is_acceptable_search_text(query):
            return _invalid_query(request)
        try:
            async with engine.begin() as connection:
                items = await record_recent(connection, session.user_id, query)
        except ValueError:
            # Sin contenido tras normalizar (p. ej. solo signos): mismo 422.
            return _invalid_query(request)
        except (OSError, SQLAlchemyError, DatabaseUnavailableError):
            return _unavailable(request)
        return _items_response(items)

    @router.delete(_PATH + "/{search_id}", include_in_schema=False, **requires_session_only())
    async def delete_one(
        request: Request,
        search_id: UUID,
        session: AuthenticatedSession = Depends(require_session),
    ) -> Response:
        try:
            async with engine.begin() as connection:
                await remove_recent(connection, session.user_id, search_id)
        except (OSError, SQLAlchemyError, DatabaseUnavailableError):
            return _unavailable(request)
        return Response(status_code=204)

    @router.delete(_PATH, include_in_schema=False, **requires_session_only())
    async def delete_all(
        request: Request, session: AuthenticatedSession = Depends(require_session)
    ) -> Response:
        try:
            async with engine.begin() as connection:
                await clear_recent(connection, session.user_id)
        except (OSError, SQLAlchemyError, DatabaseUnavailableError):
            return _unavailable(request)
        return Response(status_code=204)

    return router


def _invalid_query(request: Request) -> JSONResponse:
    return problem_response(
        status_code=422,
        title="Solicitud no válida",
        code="validation_error",
        detail=(
            f"El campo query debe tener entre 1 y {MAX_QUERY_LENGTH} caracteres, "
            "sin caracteres de control."
        ),
        request_id=request_id_of(request),
    )


def _unavailable(request: Request) -> JSONResponse:
    request_id = request_id_of(request)
    # Nunca registrar la excepción en quien llama: `str(SQLAlchemyError)` incluye
    # los parámetros, o sea la consulta del usuario.
    logger.error("recent-searches: base de datos no disponible (request_id=%s)", request_id)
    return database_unavailable_response(request_id)
