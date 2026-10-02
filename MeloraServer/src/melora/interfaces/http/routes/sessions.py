"""`POST /api/v1/auth/logout`, `GET /api/v1/me/sessions`,
`DELETE /api/v1/me/sessions/{session_id}` y `POST /api/v1/me/sessions/revoke`
(M4 §6-7.5, paso 5 de `docs/specifications/m4-sessions.md` §9).

Los cuatro son autenticados (`Depends(require_session)`): ninguno está en
`interfaces/http/public_endpoints.py`, y AT-6 (`session_enforcement.py`)
falla la build si a alguno se le olvida -- es justo el invariante para el
que existe esa prueba.

M4 no autoriza nada (§1.1): las cuatro rutas actúan solo sobre datos del
propio portador (`AuthenticatedSession.user_id`/`session_id`), nunca sobre un
identificador que llegue del cliente sin comprobar propiedad primero. El
único `403` de M4 no existe -- el rechazo es siempre `401` (sesión inválida,
ya cubierto por `require_session`) o `404` (una sesión que no es del
solicitante, §7.5, ADR-0011 §2: no se distingue de "no existe").

Toda la lógica de negocio -- las dos escrituras de una revocación completa
(sesión + familia de refresh), la comprobación de propiedad y
`revoke_sessions_for_user` -- vive en `identity/sessions.py`, que no importa
nada de FastAPI. Este módulo solo traduce HTTP: parseo del cuerpo/la ruta, el
límite de 30/min por usuario de §7.5 en los dos endpoints que lo exigen (el
de `DELETE` tiene un `session_id` distinto en cada llamada, así que no se
puede expresar como una `RateLimitRule` de `app.py`, que solo empareja método
y camino exactos -- se aplica aquí, dentro de la ruta, igual que el límite
por sesión de `routes/refresh.py`) y el mapeo de los resultados de dominio a
`problem+json`.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel

from melora.identity.sessions import (
    SessionNotFound,
    SessionRevoked,
    SessionService,
    SessionSummary,
)
from melora.interfaces.http.authentication import AuthenticatedSession, require_session
from melora.interfaces.http.capability import requires_session_only
from melora.interfaces.http.problem_json import problem_response
from melora.interfaces.http.rate_limit import RETRY_AFTER_HEADER
from melora.interfaces.http.refresh_session_rate_limit import RefreshSessionRateLimiter
from melora.platform.errors import DatabaseUnavailableError

logger = logging.getLogger(__name__)

# §3.3/§7.2 aplican el mismo margen a "base de datos no disponible" en todo
# el servidor: no es parte del contrato, es una decisión de esta
# implementación (ver `routes/auth.py`).
_DATABASE_UNAVAILABLE_RETRY_AFTER_SECONDS = 5


def _request_id(request: Request) -> str | None:
    return getattr(request.state, "request_id", None)


def _format_instant(value: datetime) -> str:
    """RFC 3339 en UTC sin fracción de segundo (ADR-0011 §1/§2; ejemplo de §7.4:
    `"2026-09-20T10:11:12Z"`, no `"...12.345678+00:00"`).
    """
    return value.astimezone(timezone.utc).replace(microsecond=0).isoformat().replace(
        "+00:00", "Z"
    )


def _session_summary_body(summary: SessionSummary) -> dict[str, object]:
    return {
        "id": str(summary.id),
        "device_name": summary.device_name,
        "platform": summary.platform,
        "created_at": _format_instant(summary.created_at),
        "last_seen_at": _format_instant(summary.last_seen_at),
        "remember_device": summary.remember_device,
        "is_current": summary.is_current,
    }


def _database_unavailable_response(request_id: str | None) -> JSONResponse:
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


def _rate_limited_response(request_id: str | None, retry_after_seconds: int) -> JSONResponse:
    response = problem_response(
        status_code=429,
        title="Demasiadas peticiones",
        code="rate_limited",
        detail="Se ha superado el límite de peticiones para esta operación de sesión.",
        request_id=request_id,
        retry_after_s=retry_after_seconds,
    )
    response.headers[RETRY_AFTER_HEADER] = str(retry_after_seconds)
    return response


def _not_found_response(request_id: str | None) -> JSONResponse:
    return problem_response(
        status_code=404,
        title="No encontrado",
        code="not_found",
        detail="No existe una sesión con ese identificador.",
        request_id=request_id,
    )


class RevokeSessionsRequestBody(BaseModel):
    """Cuerpo de `POST /api/v1/me/sessions/revoke` (§7.5): conjunto cerrado,
    ampliable de forma aditiva (ADR-0011 §1/§5). Un valor fuera de
    `{"others", "all"}` es `422 validation_error`, no un `400` de dominio.
    """

    scope: Literal["others", "all"]


def build_sessions_router(
    session_service: SessionService, mutation_rate_limiter: RefreshSessionRateLimiter
) -> APIRouter:
    """Construye el router de sesiones con el `SessionService` ya resuelto."""
    router = APIRouter()

    @router.post(
        "/api/v1/auth/logout",
        include_in_schema=False,
        status_code=204,
        **requires_session_only(),
    )
    async def logout(
        request: Request, session: AuthenticatedSession = Depends(require_session)
    ) -> Response:
        try:
            await session_service.logout(session.session_id)
        except DatabaseUnavailableError:
            logger.error(
                "auth.logout: base de datos no disponible (request_id=%s)", _request_id(request)
            )
            return _database_unavailable_response(_request_id(request))
        return Response(status_code=204)

    @router.get(
        "/api/v1/me/sessions",
        include_in_schema=False,
        **requires_session_only(),
    )
    async def list_sessions(
        request: Request, session: AuthenticatedSession = Depends(require_session)
    ) -> JSONResponse:
        try:
            sessions = await session_service.list_sessions(session.user_id, session.session_id)
        except DatabaseUnavailableError:
            logger.error(
                "me.sessions.list: base de datos no disponible (request_id=%s)",
                _request_id(request),
            )
            return _database_unavailable_response(_request_id(request))
        return JSONResponse(
            status_code=200,
            content={"items": [_session_summary_body(summary) for summary in sessions]},
        )

    @router.delete(
        "/api/v1/me/sessions/{session_id}",
        include_in_schema=False,
        status_code=204,
        **requires_session_only(),
    )
    async def revoke_one_session(
        session_id: UUID,
        request: Request,
        session: AuthenticatedSession = Depends(require_session),
    ) -> Response:
        request_id = _request_id(request)
        # §7.5: 30/min por usuario, antes de tocar la base de datos -- misma
        # razón que el límite por sesión de `/auth/refresh`.
        allowed, retry_after_seconds = mutation_rate_limiter.hit(str(session.user_id))
        if not allowed:
            return _rate_limited_response(request_id, retry_after_seconds)

        try:
            result = await session_service.revoke_one(
                user_id=session.user_id,
                session_id=session_id,
                requester_session_id=session.session_id,
            )
        except DatabaseUnavailableError:
            logger.error(
                "me.sessions.revoke_one: base de datos no disponible (request_id=%s)",
                request_id,
            )
            return _database_unavailable_response(request_id)

        if isinstance(result, SessionNotFound):
            return _not_found_response(request_id)
        assert isinstance(result, SessionRevoked)  # `RevokeOneResult` no tiene un tercer caso
        return Response(status_code=204)

    @router.post(
        "/api/v1/me/sessions/revoke",
        include_in_schema=False,
        **requires_session_only(),
    )
    async def revoke_sessions(
        body: RevokeSessionsRequestBody,
        request: Request,
        session: AuthenticatedSession = Depends(require_session),
    ) -> JSONResponse:
        request_id = _request_id(request)
        allowed, retry_after_seconds = mutation_rate_limiter.hit(str(session.user_id))
        if not allowed:
            return _rate_limited_response(request_id, retry_after_seconds)

        try:
            revoked_count = await session_service.revoke_scope(
                user_id=session.user_id,
                requester_session_id=session.session_id,
                scope=body.scope,
            )
        except DatabaseUnavailableError:
            logger.error(
                "me.sessions.revoke: base de datos no disponible (request_id=%s)", request_id
            )
            return _database_unavailable_response(request_id)

        return JSONResponse(status_code=200, content={"revoked_count": revoked_count})

    return router
