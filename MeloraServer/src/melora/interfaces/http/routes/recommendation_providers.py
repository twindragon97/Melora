"""`GET /api/v1/me/recommendation-providers`: de dónde salen las recomendaciones de esta instancia.

Es estado de la instancia, no del usuario, así que lo ve cualquier sesión. La respuesta no lleva salud
detallada ni secretos: sólo id, estado y capacidades.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable

from fastapi import APIRouter, Depends, Request
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine

from melora.identity.session_validation import AuthenticatedSession
from melora.interfaces.http.authentication import require_session
from melora.interfaces.http.capability import requires_session_only
from melora.interfaces.http.routes.search import database_unavailable_response, request_id_of
from melora.personalization.graph_inputs_reader import read_graph_inputs
from melora.personalization.graph_provider_access import GraphProviderInputs
from melora.personalization.recommendation_providers import recommendation_providers
from melora.platform.errors import DatabaseUnavailableError

logger = logging.getLogger(__name__)

_PATH = "/api/v1/me/recommendation-providers"

GraphInputsReader = Callable[[], Awaitable[GraphProviderInputs]]


def build_graph_inputs_reader(
    engine: AsyncEngine, lastfm_key_configured: Callable[[], bool]
) -> GraphInputsReader:
    async def read() -> GraphProviderInputs:
        async with engine.connect() as connection:
            return await read_graph_inputs(connection, lastfm_key_configured=lastfm_key_configured())

    return read


def build_recommendation_providers_router(read_inputs: GraphInputsReader) -> APIRouter:
    router = APIRouter()

    @router.get(_PATH, include_in_schema=False, **requires_session_only())
    async def get_recommendation_providers(
        request: Request, session: AuthenticatedSession = Depends(require_session)
    ) -> object:
        try:
            inputs = await read_inputs()
        except (OSError, SQLAlchemyError, DatabaseUnavailableError):
            request_id = request_id_of(request)
            logger.error("me/recommendation-providers: base de datos no disponible (request_id=%s)", request_id)
            return database_unavailable_response(request_id)
        return {
            "providers": [
                {"id": provider.id, "state": provider.state, "capabilities": list(provider.capabilities)}
                for provider in recommendation_providers(inputs)
            ]
        }

    return router
