"""`PATCH /api/v1/me/email` (M24a-1b S1, ADR-0039 §5): cambiar o quitar el propio email.

Exige una sesión válida y nada más (`requires_session_only`). La lógica vive en
`identity/email_change.py`; aquí sólo se traduce HTTP.

- Contraseña actual errónea: `403 auth.invalid_current_password`, **nunca** `401` (M24a §0.3).
- `400 users.email_invalid` no calcula Argon2: la sintaxis va primero.
- `409 users.email_taken`: otra cuenta tiene ese correo, sin distinguir mayúsculas.
- Límite por cuenta, 5/min, con el mismo limitador que `me_password` y, además, 5/min por IP en
  `app.py`. Se aplica antes de verificar nada y cuenta todos los intentos.
- `Cache-Control: no-store`: el cuerpo lleva una contraseña y un correo.
- Nunca se registra un correo ni una contraseña.
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field

from melora.identity.email_change import (
    CurrentPasswordRejected,
    EmailChanged,
    EmailChangeService,
    EmailInvalid,
    EmailTaken,
    SessionRevoked,
)
from melora.identity.session_validation import AuthenticatedSession
from melora.interfaces.http.authentication import require_session
from melora.interfaces.http.capability import requires_session_only
from melora.interfaces.http.problem_json import problem_response
from melora.interfaces.http.rate_limit import RETRY_AFTER_HEADER
from melora.interfaces.http.refresh_session_rate_limit import RefreshSessionRateLimiter
from melora.platform.errors import DatabaseUnavailableError

logger = logging.getLogger(__name__)

ME_EMAIL_PATH = "/api/v1/me/email"

# Mismo tope que el login: una contraseña más larga no pudo establecerse.
_CURRENT_PASSWORD_MAX_LENGTH = 256
_DATABASE_UNAVAILABLE_RETRY_AFTER_SECONDS = 5
_NO_STORE = "no-store"


class ChangeEmailRequestBody(BaseModel):
    """`email` sin tope aquí: la regla de `account_rules` responde `400 users.email_invalid`, no un `422`."""

    current_password: str = Field(min_length=1, max_length=_CURRENT_PASSWORD_MAX_LENGTH)
    email: str | None


def _no_store(response: Response) -> Response:
    response.headers["Cache-Control"] = _NO_STORE
    return response


def build_me_email_router(
    service: EmailChangeService, rate_limiter: RefreshSessionRateLimiter
) -> APIRouter:
    router = APIRouter()

    @router.patch(ME_EMAIL_PATH, include_in_schema=False, **requires_session_only())
    async def change_email(
        body: ChangeEmailRequestBody,
        request: Request,
        session: AuthenticatedSession = Depends(require_session),
    ) -> Response:
        request_id = getattr(request.state, "request_id", None)

        allowed, retry_after_seconds = rate_limiter.hit(str(session.user_id))
        if not allowed:
            response = problem_response(
                status_code=429,
                title="Demasiadas peticiones",
                code="rate_limited",
                detail="Se ha superado el límite de intentos para esta cuenta.",
                request_id=request_id,
                retry_after_s=retry_after_seconds,
            )
            response.headers[RETRY_AFTER_HEADER] = str(retry_after_seconds)
            return _no_store(response)

        try:
            result = await service.change_email(
                user_id=session.user_id,
                session_id=session.session_id,
                current_password=body.current_password,
                email=body.email,
            )
        except DatabaseUnavailableError:
            # Mensaje fijo, nunca `str(exc)`: un error de SQLAlchemy puede llevar el correo nuevo.
            logger.error("me.email: base de datos no disponible (request_id=%s)", request_id)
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

        if isinstance(result, EmailInvalid):
            return _no_store(
                problem_response(
                    status_code=400,
                    title="Correo no válido",
                    code="users.email_invalid",
                    detail=f"El correo {result.reason}",
                    request_id=request_id,
                )
            )
        if isinstance(result, CurrentPasswordRejected):
            logger.info("me.email: contraseña actual rechazada (request_id=%s)", request_id)
            return _no_store(
                problem_response(
                    status_code=403,
                    title="Contraseña actual incorrecta",
                    code="auth.invalid_current_password",
                    detail="La contraseña actual no es correcta.",
                    request_id=request_id,
                )
            )
        if isinstance(result, SessionRevoked):
            logger.warning("me.email: la sesión se revocó durante el cambio (request_id=%s)", request_id)
            return _no_store(
                problem_response(
                    status_code=401,
                    title="No autenticado",
                    code="auth.session_revoked",
                    detail="La sesión ha terminado.",
                    request_id=request_id,
                )
            )
        if isinstance(result, EmailTaken):
            logger.info("me.email: correo ya en uso (request_id=%s)", request_id)
            return _no_store(
                problem_response(
                    status_code=409,
                    title="Correo en uso",
                    code="users.email_taken",
                    detail="Ya existe una cuenta con ese correo.",
                    request_id=request_id,
                )
            )
        assert isinstance(result, EmailChanged)  # `EmailChangeResult` no tiene un sexto caso
        logger.info("me.email: correo cambiado (request_id=%s)", request_id)
        return _no_store(Response(status_code=204))

    return router
