"""`POST /api/v1/auth/credential-reset/redeem` (M24a-4 S2, ADR-0039 §3): pública, sin sesión.

Cualquier fallo es el mismo 400 `auth.reset_invalid`; el éxito es 204 y **no abre sesión**. Nunca se loguea el
código, la contraseña ni el cuerpo.
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, ConfigDict, Field

from melora.identity.credential_reset_redeem import (
    CredentialResetRedeemService,
    RateLimited,
    ResetInvalid,
)
from melora.interfaces.http.problem_json import problem_response
from melora.interfaces.http.rate_limit import RETRY_AFTER_HEADER, client_rate_limit_key
from melora.interfaces.http.routes.auth import (
    _NO_STORE,
    _PASSWORD_MAX_LENGTH,
    _database_unavailable_response,
    _request_id,
)
from melora.platform.errors import DatabaseUnavailableError

logger = logging.getLogger(__name__)

# Igual que register: un código más largo no puede ser uno nuestro.
_CODE_MAX_LENGTH = 1024


class CredentialResetRedeemBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: str = Field(min_length=1, max_length=_CODE_MAX_LENGTH)
    new_password: str = Field(min_length=1, max_length=_PASSWORD_MAX_LENGTH)


def build_auth_credential_reset_router(service: CredentialResetRedeemService) -> APIRouter:
    router = APIRouter()

    @router.post("/api/v1/auth/credential-reset/redeem", include_in_schema=False)
    async def redeem(body: CredentialResetRedeemBody, request: Request) -> Response:
        request_id = _request_id(request)
        try:
            result = await service.redeem(
                raw_code=body.code,
                new_password=body.new_password,
                client_key=client_rate_limit_key(request.scope),
            )
        except DatabaseUnavailableError:
            # Mensaje fijo, nunca `str(exc)`: puede arrastrar el DSN o parámetros de la sentencia.
            logger.error("auth.credential_reset: base de datos no disponible (request_id=%s)", request_id)
            return _database_unavailable_response(request_id)

        if isinstance(result, RateLimited):
            response = problem_response(
                status_code=429,
                title="Demasiadas peticiones",
                code="rate_limited",
                detail="Demasiados intentos con códigos no válidos desde esta dirección.",
                request_id=request_id,
                retry_after_s=result.retry_after_seconds,
            )
            response.headers[RETRY_AFTER_HEADER] = str(result.retry_after_seconds)
        elif isinstance(result, ResetInvalid):
            response: Response = problem_response(
                status_code=400,
                title="Reset no válido",
                code="auth.reset_invalid",
                detail="El código de reset no es válido o ha caducado.",
                request_id=request_id,
            )
        else:
            logger.info("auth.credential_reset: reset canjeado")
            response = Response(status_code=204)
        response.headers["Cache-Control"] = _NO_STORE
        return response

    return router
