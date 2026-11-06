"""`POST /api/v1/me/password` (M24a §1.4, ADR-0039 §5): cambiar la propia contraseña.

Exige una sesión válida y nada más (`requires_session_only`): cambiar la propia credencial no
es ninguno de los permisos del catálogo. Toda la lógica vive en `identity/password_change.py`;
aquí sólo se traduce HTTP.

- Una contraseña actual errónea es `403 auth.invalid_current_password`, **nunca** `401` (M24a §0.3):
  un `401` hace que el cliente trate la sesión como muerta y la cierre, y quien se equivoca al
  teclear no debe salir de la aplicación.
- `400 auth.password_policy` no calcula Argon2: la política va primero.
- Límite por cuenta, 5/min, con el mismo limitador por clave que `/auth/reauth` (el login no
  tiene un tope duro por cuenta, sólo un retardo progresivo) y, además, 5/min por IP en
  `app.py`. Se aplica antes de verificar nada. El contador cuenta TODOS los intentos, tambien los
  `400 auth.password_policy` (que no calculan Argon2); es una decision aceptada, no un descuido.
- `Cache-Control: no-store`: el cuerpo lleva dos credenciales.
- Nunca se registra una contraseña, su longitud ni un hash.
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field

from melora.identity.password_change import (
    CurrentPasswordRejected,
    PasswordChanged,
    PasswordChangeService,
    PasswordPolicyViolated,
)
from melora.identity.session_validation import AuthenticatedSession
from melora.interfaces.http.authentication import require_session
from melora.interfaces.http.capability import requires_session_only
from melora.interfaces.http.problem_json import problem_response
from melora.interfaces.http.rate_limit import RETRY_AFTER_HEADER
from melora.interfaces.http.refresh_session_rate_limit import RefreshSessionRateLimiter
from melora.platform.errors import DatabaseUnavailableError

logger = logging.getLogger(__name__)

ME_PASSWORD_PATH = "/api/v1/me/password"

# Mismo tope que el login: una contraseña más larga no pudo establecerse.
_CURRENT_PASSWORD_MAX_LENGTH = 256
_DATABASE_UNAVAILABLE_RETRY_AFTER_SECONDS = 5
_NO_STORE = "no-store"


class ChangePasswordRequestBody(BaseModel):
    """Ninguna se recorta ni se normaliza: un espacio final forma parte de ella.

    `new_password` no lleva `min_length`/`max_length` aquí: la política (ADR-0006 §4) responde
    `400 auth.password_policy` con su mensaje, no un `422` genérico.
    """

    current_password: str = Field(min_length=1, max_length=_CURRENT_PASSWORD_MAX_LENGTH)
    new_password: str


def _no_store(response: Response) -> Response:
    response.headers["Cache-Control"] = _NO_STORE
    return response


def build_me_password_router(
    service: PasswordChangeService, rate_limiter: RefreshSessionRateLimiter
) -> APIRouter:
    router = APIRouter()

    @router.post(ME_PASSWORD_PATH, include_in_schema=False, **requires_session_only())
    async def change_password(
        body: ChangePasswordRequestBody,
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
            result = await service.change_password(
                user_id=session.user_id,
                session_id=session.session_id,
                current_password=body.current_password,
                new_password=body.new_password,
            )
        except DatabaseUnavailableError:
            # Mensaje fijo, nunca `str(exc)`: un error de SQLAlchemy puede llevar el hash nuevo.
            logger.error("me.password: base de datos no disponible (request_id=%s)", request_id)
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

        if isinstance(result, PasswordPolicyViolated):
            return _no_store(
                problem_response(
                    status_code=400,
                    title="Contraseña no válida",
                    code="auth.password_policy",
                    detail=result.reason,
                    request_id=request_id,
                )
            )
        if isinstance(result, CurrentPasswordRejected):
            logger.info("me.password: contraseña actual rechazada (request_id=%s)", request_id)
            return _no_store(
                problem_response(
                    status_code=403,
                    title="Contraseña actual incorrecta",
                    code="auth.invalid_current_password",
                    detail="La contraseña actual no es correcta.",
                    request_id=request_id,
                )
            )
        assert isinstance(result, PasswordChanged)  # `PasswordChangeResult` no tiene un cuarto caso
        logger.info("me.password: contraseña cambiada (request_id=%s)", request_id)
        return _no_store(Response(status_code=204))

    return router
