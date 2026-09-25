"""`POST /api/v1/auth/refresh` (M4 §4 y §7.2): rotación, gracia y reutilización.

Endpoint público (`interfaces/http/public_endpoints.py`): no exige `Bearer`,
el propio refresh token en el cuerpo es la credencial -- AT-6 lo exime por
esa lista, no porque nadie lo haya olvidado.

Toda la lógica de negocio -- el `UPDATE` atómico, la ventana de gracia, la
detección de reutilización y la revocación de familia -- vive en
`identity/refresh.py`, que no importa nada de FastAPI. Este módulo solo
traduce HTTP: parseo del cuerpo, el límite de 60/min por sesión (§7.2; el de
60/min por IP lo aplica `RateLimitMiddleware` en `app.py`, igual que el
login) y el mapeo de `RefreshResult` a `problem+json` con
`Cache-Control: no-store` -- esta ruta devuelve credenciales, igual que
`POST /api/v1/auth/login`.
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from melora.identity.refresh import (
    RefreshRejected,
    RefreshService,
    RefreshSuccess,
    refresh_token_session_prefix,
)
from melora.interfaces.http.problem_json import problem_response
from melora.interfaces.http.rate_limit import RETRY_AFTER_HEADER
from melora.interfaces.http.refresh_session_rate_limit import RefreshSessionRateLimiter
from melora.platform.errors import DatabaseUnavailableError

logger = logging.getLogger(__name__)

# 32 caracteres hex (session_id sin guiones) + "." + 43 caracteres base64url
# (secreto de 256 bits) = 76; margen generoso para no acoplar este límite a
# la forma exacta del token (§4.1 puede cambiar el tamaño del secreto sin
# romper esto).
_REFRESH_TOKEN_MAX_LENGTH = 512

_NO_STORE = "no-store"

# §3.3/§7.2: igual que login y que `require_session`, un fallo de base de
# datos es `503`, nunca un veredicto sobre la credencial.
_DATABASE_UNAVAILABLE_RETRY_AFTER_SECONDS = 5


class RefreshRequestBody(BaseModel):
    """Cuerpo de `POST /api/v1/auth/refresh` (§7.2): un único campo, siempre
    en el cuerpo, nunca en la URL ni en una cabecera propia.
    """

    refresh_token: str = Field(min_length=1, max_length=_REFRESH_TOKEN_MAX_LENGTH)


def _request_id(request: Request) -> str | None:
    return getattr(request.state, "request_id", None)


def _refresh_success_body(result: RefreshSuccess) -> dict[str, object]:
    issued = result.issued
    return {
        "access_token": issued.access_token,
        "token_type": "Bearer",
        "expires_in": issued.access_token_expires_in,
        "refresh_token": issued.refresh_token,
        "refresh_expires_in": issued.refresh_expires_in,
        "session_id": str(issued.session_id),
    }


def _rejected_response(code: str, request_id: str | None) -> JSONResponse:
    response = problem_response(
        status_code=401,
        title="No autenticado",
        code=code,
        detail="El refresh token no es válido o la sesión ha terminado.",
        request_id=request_id,
    )
    response.headers["Cache-Control"] = _NO_STORE
    return response


def _database_unavailable_response(request_id: str | None) -> JSONResponse:
    response = problem_response(
        status_code=503,
        title="Servicio no disponible",
        code="unavailable",
        detail="No se pudo completar el refresh: la base de datos no está disponible.",
        request_id=request_id,
        retry_after_s=_DATABASE_UNAVAILABLE_RETRY_AFTER_SECONDS,
    )
    response.headers[RETRY_AFTER_HEADER] = str(_DATABASE_UNAVAILABLE_RETRY_AFTER_SECONDS)
    response.headers["Cache-Control"] = _NO_STORE
    return response


def _session_rate_limited_response(request_id: str | None, retry_after_seconds: int) -> JSONResponse:
    response = problem_response(
        status_code=429,
        title="Demasiadas peticiones",
        code="rate_limited",
        detail="Se ha superado el límite de peticiones de refresco para esta sesión.",
        request_id=request_id,
        retry_after_s=retry_after_seconds,
    )
    response.headers[RETRY_AFTER_HEADER] = str(retry_after_seconds)
    response.headers["Cache-Control"] = _NO_STORE
    return response


def build_refresh_router(
    refresh_service: RefreshService, session_rate_limiter: RefreshSessionRateLimiter
) -> APIRouter:
    """Construye el router de refresh con el `RefreshService` ya resuelto."""
    router = APIRouter()

    @router.post("/api/v1/auth/refresh", include_in_schema=False)
    async def refresh(body: RefreshRequestBody, request: Request) -> JSONResponse:
        request_id = _request_id(request)

        # §7.2: 60/min por sesión, antes de tocar la base de datos -- la
        # clave sale del prefijo del cuerpo, no de la IP (eso lo cubre
        # `RateLimitMiddleware`, ya aplicado a esta misma ruta en `app.py`).
        session_key = refresh_token_session_prefix(body.refresh_token)
        allowed, retry_after_seconds = session_rate_limiter.hit(session_key)
        if not allowed:
            return _session_rate_limited_response(request_id, retry_after_seconds)

        try:
            result = await refresh_service.rotate(body.refresh_token)
        except DatabaseUnavailableError:
            # Mensaje fijo, nunca `str(exc)` (mismo motivo que `routes/auth.py`):
            # un error de SQLAlchemy puede llevar el DSN, y el DSN lleva la
            # contraseña del rol de base de datos.
            logger.error(
                "auth.refresh: base de datos no disponible (request_id=%s)", request_id
            )
            return _database_unavailable_response(request_id)

        if isinstance(result, RefreshSuccess):
            logger.info(
                "auth.refresh: rotación completada session_id=%s", result.issued.session_id
            )
            response = JSONResponse(status_code=200, content=_refresh_success_body(result))
            response.headers["Cache-Control"] = _NO_STORE
            return response

        assert isinstance(result, RefreshRejected)  # `RefreshResult` no tiene un tercer caso
        return _rejected_response(result.code, request_id)

    return router
