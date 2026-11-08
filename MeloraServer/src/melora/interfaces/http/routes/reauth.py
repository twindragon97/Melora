"""`POST /api/v1/auth/reauth` (M5b §4, ADR-0006 §8): confirmar la contraseña de la sesión.

Exige una sesión válida y **nada más** (`requires_session_only`): reautenticarse
a uno mismo no es ninguno de los 25 permisos del catálogo y no debe serlo. No
está en la lista de endpoints públicos: sin sesión no hay a quién reautenticar.

Toda la lógica -- verificación con coste equivalente, escritura de
`session.reauth_at` -- vive en `identity/reauth.py`. Este módulo traduce HTTP:

- La contraseña es de **la cuenta dueña de la sesión**, no se acepta un usuario
  en el cuerpo, así que el endpoint no puede usarse para sondear otras cuentas.
- Un único `403 auth.invalid_current_password` (convención de M24a: contraseña
  errónea en una ruta con sesión nunca es `401`, porque el cliente trata un `401`
  que no es de token como sesión muerta y la cierra), sin decir si falló la
  contraseña, la cuenta o la sesión. No cierra la sesión: un error al teclear no
  debe sacar al usuario.
- `Cache-Control: no-store` en toda respuesta propia: el cuerpo de la petición
  lleva una credencial, igual que el login.
- Límite doble, porque la IP sola no basta frente a quien ya tiene un token
  robado y puede cambiar de IP: 5/min por IP (`RateLimitMiddleware`, como el
  login) y 5/min por usuario, aquí, con el mismo limitador por clave que usan las
  rutas de `/me/sessions`.
- Nunca se registra la contraseña, ni su longitud, ni un hash de ella.
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from melora.identity.reauth import REAUTH_MAX_AGE, Reauthenticated, ReauthService
from melora.identity.session_validation import AuthenticatedSession
from melora.interfaces.http.authentication import require_session
from melora.interfaces.http.capability import requires_session_only
from melora.interfaces.http.problem_json import problem_response
from melora.interfaces.http.rate_limit import RETRY_AFTER_HEADER
from melora.interfaces.http.refresh_session_rate_limit import RefreshSessionRateLimiter
from melora.platform.errors import DatabaseUnavailableError

logger = logging.getLogger(__name__)

# Mismo tope que `LoginRequestBody`: una contraseña más larga no pudo
# establecerse, así que no hace falta pasarla por Argon2id.
_PASSWORD_MAX_LENGTH = 256
_DATABASE_UNAVAILABLE_RETRY_AFTER_SECONDS = 5
_NO_STORE = "no-store"


class ReauthRequestBody(BaseModel):
    """`password` nunca se recorta ni se normaliza: un espacio final forma parte de ella."""

    password: str = Field(min_length=1, max_length=_PASSWORD_MAX_LENGTH)


def _request_id(request: Request) -> str | None:
    return getattr(request.state, "request_id", None)


def _no_store(response: JSONResponse) -> JSONResponse:
    response.headers["Cache-Control"] = _NO_STORE
    return response


def build_reauth_router(
    reauth_service: ReauthService, reauth_rate_limiter: RefreshSessionRateLimiter
) -> APIRouter:
    router = APIRouter()

    @router.post("/api/v1/auth/reauth", include_in_schema=False, **requires_session_only())
    async def reauthenticate(
        body: ReauthRequestBody,
        request: Request,
        session: AuthenticatedSession = Depends(require_session),
    ) -> JSONResponse:
        request_id = _request_id(request)

        # Antes de verificar nada: cada intento cuesta una verificación de
        # Argon2id, que es justo lo que este límite acota.
        allowed, retry_after_seconds = reauth_rate_limiter.hit(str(session.user_id))
        if not allowed:
            response = problem_response(
                status_code=429,
                title="Demasiadas peticiones",
                code="rate_limited",
                detail="Se ha superado el límite de peticiones para esta ruta.",
                request_id=request_id,
                retry_after_s=retry_after_seconds,
            )
            response.headers[RETRY_AFTER_HEADER] = str(retry_after_seconds)
            return _no_store(response)

        try:
            result = await reauth_service.reauthenticate(
                user_id=session.user_id, session_id=session.session_id, password=body.password
            )
        except DatabaseUnavailableError:
            # Mensaje fijo, nunca `str(exc)`: un error de SQLAlchemy puede llevar
            # el DSN (`.claude/rules/security.md`).
            logger.error("auth.reauth: base de datos no disponible (request_id=%s)", request_id)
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

        if not isinstance(result, Reauthenticated):
            logger.info("auth.reauth: rechazada (request_id=%s)", request_id)
            return _no_store(
                problem_response(
                    status_code=403,
                    title="Contraseña actual incorrecta",
                    code="auth.invalid_current_password",
                    detail="La contraseña no es correcta.",
                    request_id=request_id,
                )
            )

        logger.info("auth.reauth: reautenticada (request_id=%s)", request_id)
        return _no_store(
            JSONResponse(
                status_code=200,
                content={
                    "reauthenticated_at": result.reauthenticated_at.isoformat(),
                    "fresh_for_seconds": int(REAUTH_MAX_AGE.total_seconds()),
                },
            )
        )

    return router
