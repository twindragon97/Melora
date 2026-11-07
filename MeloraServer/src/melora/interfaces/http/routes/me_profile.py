"""`PATCH /api/v1/me/profile` (M24a-1b S2): cambiar el propio nombre para mostrar.

Sólo exige sesión (`requires_session_only`); sin contraseña actual ni reautenticación. `204` si va bien (o si
el valor ya era ese), `400 users.display_name_invalid`. La lógica vive en `identity/profile_change.py`.
Nunca se registra el nombre.
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, Request
from fastapi.responses import Response
from pydantic import BaseModel

from melora.identity.profile_change import (
    AccountUnavailable,
    DisplayNameInvalid,
    ProfileChangeService,
)
from melora.identity.session_validation import AuthenticatedSession
from melora.interfaces.http.authentication import require_session
from melora.interfaces.http.capability import requires_session_only
from melora.interfaces.http.problem_json import problem_response
from melora.interfaces.http.rate_limit import RETRY_AFTER_HEADER
from melora.interfaces.http.refresh_session_rate_limit import RefreshSessionRateLimiter
from melora.platform.errors import DatabaseUnavailableError

logger = logging.getLogger(__name__)

ME_PROFILE_PATH = "/api/v1/me/profile"

_DATABASE_UNAVAILABLE_RETRY_AFTER_SECONDS = 5
_NO_STORE = "no-store"


class ChangeProfileRequestBody(BaseModel):
    """Sin tope aquí: la regla de `account_rules` responde `400`, no un `422`."""

    display_name: str | None


def _no_store(response: Response) -> Response:
    response.headers["Cache-Control"] = _NO_STORE
    return response


def build_me_profile_router(
    service: ProfileChangeService, rate_limiter: RefreshSessionRateLimiter
) -> APIRouter:
    router = APIRouter()

    @router.patch(ME_PROFILE_PATH, include_in_schema=False, **requires_session_only())
    async def change_profile(
        body: ChangeProfileRequestBody,
        request: Request,
        session: AuthenticatedSession = Depends(require_session),
    ) -> Response:
        request_id = getattr(request.state, "request_id", None)

        # Cada cambio escribe una fila de auditoría: sin tope, un cliente roto llenaría el diario.
        allowed, retry_after_seconds = rate_limiter.hit(str(session.user_id))
        if not allowed:
            response = problem_response(
                status_code=429,
                title="Demasiadas peticiones",
                code="rate_limited",
                detail="Se ha superado el límite de cambios para esta cuenta.",
                request_id=request_id,
                retry_after_s=retry_after_seconds,
            )
            response.headers[RETRY_AFTER_HEADER] = str(retry_after_seconds)
            return _no_store(response)

        try:
            result = await service.change_display_name(
                user_id=session.user_id,
                session_id=session.session_id,
                display_name=body.display_name,
            )
        except DatabaseUnavailableError:
            # Mensaje fijo, nunca `str(exc)`: un error de SQLAlchemy puede llevar el nombre nuevo.
            logger.error("me.profile: base de datos no disponible (request_id=%s)", request_id)
            response = problem_response(
                status_code=503,
                title="Servicio no disponible",
                code="unavailable",
                detail="No se pudo completar la operación: la base de datos no está disponible.",
                request_id=request_id,
                retry_after_s=_DATABASE_UNAVAILABLE_RETRY_AFTER_SECONDS,
            )
            response.headers[RETRY_AFTER_HEADER] = str(_DATABASE_UNAVAILABLE_RETRY_AFTER_SECONDS)
            return _no_store(response)

        if isinstance(result, DisplayNameInvalid):
            return _no_store(
                problem_response(
                    status_code=400,
                    title="Nombre no válido",
                    code="users.display_name_invalid",
                    detail=f"El nombre {result.reason}",
                    request_id=request_id,
                )
            )
        if isinstance(result, AccountUnavailable):
            logger.warning("me.profile: la cuenta ya no está activa (request_id=%s)", request_id)
            return _no_store(
                problem_response(
                    status_code=401,
                    title="No autenticado",
                    code="auth.session_revoked",
                    detail="La sesión ha terminado.",
                    request_id=request_id,
                )
            )
        logger.info("me.profile: nombre para mostrar cambiado (request_id=%s)", request_id)
        return _no_store(Response(status_code=204))

    return router
