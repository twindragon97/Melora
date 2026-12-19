"""`GET` y `PUT /api/v1/me/personalization/settings`.

El usuario sale siempre de la sesión, nunca del cuerpo. `GET` no crea fila: sin ella el valor es `true`.
`PUT` hace upsert por `user_id` y, en la misma transacción, adelanta `next_eval_at` si ya hay fila de
readiness (nunca la crea y no llama a Last.fm). La preferencia no depende del vínculo con Last.fm.
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, StrictBool
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine

from melora.data.advisory_lock import (
    acquire_personalization_instance_gate,
    acquire_personalization_user_lock,
)
from melora.identity.session_validation import AuthenticatedSession
from melora.interfaces.http.authentication import require_session
from melora.interfaces.http.capability import requires_session_only
from melora.interfaces.http.routes.search import database_unavailable_response, request_id_of
from melora.platform.errors import DatabaseUnavailableError

logger = logging.getLogger(__name__)

_PATH = "/api/v1/me/personalization/settings"
#: Valor cuando el usuario no ha guardado nada (el del prototipo).
DEFAULT_USE_LISTENING_HISTORY = True

_SELECT = text("SELECT use_listening_history FROM personalization_settings WHERE user_id = :user_id")
_UPSERT = text(
    "INSERT INTO personalization_settings (user_id, use_listening_history, updated_at) "
    "VALUES (:user_id, :value, now()) "
    "ON CONFLICT (user_id) DO UPDATE SET use_listening_history = EXCLUDED.use_listening_history, "
    "updated_at = now()"
)
_BRING_FORWARD = text("UPDATE personalization_readiness SET next_eval_at = now() WHERE user_id = :user_id")


class PersonalizationSettingsBody(BaseModel):
    model_config = {"extra": "forbid"}

    use_listening_history: StrictBool


def build_personalization_settings_router(engine: AsyncEngine) -> APIRouter:
    router = APIRouter()

    @router.get(_PATH, include_in_schema=False, **requires_session_only())
    async def get_settings(
        request: Request, session: AuthenticatedSession = Depends(require_session)
    ) -> object:
        try:
            async with engine.connect() as connection:
                stored = (await connection.execute(_SELECT, {"user_id": session.user_id})).scalar_one_or_none()
        except (OSError, SQLAlchemyError, DatabaseUnavailableError):
            return _unavailable(request)
        return {"use_listening_history": DEFAULT_USE_LISTENING_HISTORY if stored is None else stored}

    @router.put(_PATH, include_in_schema=False, **requires_session_only())
    async def put_settings(
        request: Request,
        body: PersonalizationSettingsBody,
        session: AuthenticatedSession = Depends(require_session),
    ) -> object:
        params = {"user_id": session.user_id}
        try:
            async with engine.begin() as connection:
                # Cerrojos antes que cualquier fila: el borrado de cuenta toma la misma secuencia, y escribir antes
                # formaría un ciclo con él. Un cerrojo ocupado sale como 503 (`DatabaseUnavailableError`).
                await acquire_personalization_instance_gate(connection, exclusive=False)
                await acquire_personalization_user_lock(connection, session.user_id)
                await connection.execute(_UPSERT, {**params, "value": body.use_listening_history})
                await connection.execute(_BRING_FORWARD, params)
        except (OSError, SQLAlchemyError, DatabaseUnavailableError):
            return _unavailable(request)
        return {"use_listening_history": body.use_listening_history}

    return router


def _unavailable(request: Request) -> object:
    request_id = request_id_of(request)
    logger.error("me/personalization/settings: base de datos no disponible (request_id=%s)", request_id)
    return database_unavailable_response(request_id)
