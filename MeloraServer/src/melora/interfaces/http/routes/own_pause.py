"""Pausa propia de las descargas (M15 S7a2; ADR-0028 §6).

- `POST /api/v1/me/downloads/pause` -> `200 {"paused_by_you": true, "version"}`;
- `POST /api/v1/me/downloads/resume` -> `200 {"paused_by_you": false, "version"}`.

Sin cuerpo, permiso `downloads.manage.own`, y el mismo limitador por usuario que
la rotación (los cuatro endpoints de cola de M15 comparten cupo). `PauseResult.wrote`
no sale en la respuesta: `resume` lo usa para despertar al drenador (S7a3).
"""

from __future__ import annotations

import logging
from collections.abc import Callable

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse

from melora.acquisition.own_pause import OwnPauseService, PauseResult
from melora.identity.permissions import Permission
from melora.identity.session_validation import AuthenticatedSession
from melora.interfaces.http.authentication import require_session
from melora.interfaces.http.capability import requires_permission
from melora.interfaces.http.refresh_session_rate_limit import RefreshSessionRateLimiter
from melora.interfaces.http.routes.queue_rotation import (
    _database_unavailable_response,
    _rate_limited_response,
    _request_id,
)
from melora.platform.errors import DatabaseUnavailableError

logger = logging.getLogger(__name__)


def _result_response(result: PauseResult) -> JSONResponse:
    return JSONResponse(
        status_code=200,
        content={"paused_by_you": result.paused_by_you, "version": result.version},
    )


def build_own_pause_router(
    service: OwnPauseService,
    rate_limiter: RefreshSessionRateLimiter,
    on_resumed: Callable[[], None] | None = None,
) -> APIRouter:
    """`on_resumed` se llama solo si la reanudación escribió (`wrote`): despierta
    al drenador para que sus items diferidos no esperen al sondeo."""
    router = APIRouter()

    @router.post(
        "/api/v1/me/downloads/pause",
        include_in_schema=False,
        **requires_permission(Permission.DOWNLOADS_MANAGE_OWN),
    )
    async def pause_downloads(
        request: Request, session: AuthenticatedSession = Depends(require_session)
    ) -> JSONResponse:
        request_id = _request_id(request)
        allowed, retry_after_s = rate_limiter.hit(str(session.user_id))
        if not allowed:
            return _rate_limited_response(request_id, retry_after_s)
        try:
            result = await service.pause(user_id=session.user_id)
        except DatabaseUnavailableError:
            logger.error("own_pause.pause: base de datos no disponible (request_id=%s)", request_id)
            return _database_unavailable_response(request_id)
        return _result_response(result)

    @router.post(
        "/api/v1/me/downloads/resume",
        include_in_schema=False,
        **requires_permission(Permission.DOWNLOADS_MANAGE_OWN),
    )
    async def resume_downloads(
        request: Request, session: AuthenticatedSession = Depends(require_session)
    ) -> JSONResponse:
        request_id = _request_id(request)
        allowed, retry_after_s = rate_limiter.hit(str(session.user_id))
        if not allowed:
            return _rate_limited_response(request_id, retry_after_s)
        try:
            result = await service.resume(user_id=session.user_id)
        except DatabaseUnavailableError:
            logger.error(
                "own_pause.resume: base de datos no disponible (request_id=%s)", request_id
            )
            return _database_unavailable_response(request_id)
        if result.wrote and on_resumed is not None:
            on_resumed()
        return _result_response(result)

    return router
