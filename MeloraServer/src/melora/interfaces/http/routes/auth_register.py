"""`POST /api/v1/auth/register` (M24a-3 S5b): alta por invitación y sesión abierta.

Vive aparte de `routes/auth.py` para no mezclar el login con un alta que muta
estado, pero reutiliza de él los límites del cuerpo y `_login_success_body`: la
respuesta de éxito es exactamente la de un login (el cliente la lee igual).

Ruta pública (`public_endpoints.py`): quien llega no tiene cuenta. El cupo por
IP (5/h, N2) lo aplica el servicio solo a intentos con código no canjeable; la
ruta le pasa la clave de cliente (la del `RateLimitMiddleware`) y traduce a 429.

Registro seguro: nunca se loguea el código, la contraseña ni el cuerpo. En éxito
se loguea el `username`, como hace el login.
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from melora.identity.invitation_register import (
    InvitationInvalid,
    InvitationRegisterService,
    JournalUnavailableForRegister,
    PasswordPolicyRejected,
    RateLimited,
    Registered,
    UsernameInvalid,
    UsernameTaken,
)
from melora.identity.login import (
    LoginCredentials,
    LoginService,
    normalize_device_id,
    normalize_device_name,
    normalize_platform,
)
from melora.interfaces.http.problem_json import problem_response
from melora.interfaces.http.rate_limit import RETRY_AFTER_HEADER, client_rate_limit_key
from melora.interfaces.http.routes.auth import (
    _DEVICE_ID_BODY_MAX_LENGTH,
    _DEVICE_NAME_MAX_LENGTH,
    _NO_STORE,
    _PASSWORD_MAX_LENGTH,
    _database_unavailable_response,
    _login_success_body,
    _request_id,
)
from melora.platform.errors import DatabaseUnavailableError

logger = logging.getLogger(__name__)

# Igual que el preview: un código más largo no puede ser uno nuestro.
_CODE_MAX_LENGTH = 1024
# Solo acota la memoria; la regla real de nombre de usuario es del servicio.
_USERNAME_BODY_MAX_LENGTH = 256
_RETRY_AFTER_SECONDS = 5


class RegisterRequestBody(BaseModel):
    """`username` no se recorta: un espacio sobrante lo rechaza el servicio
    (`auth.username_invalid`), no esta capa. `password` tampoco se toca.
    """

    model_config = ConfigDict(extra="forbid")

    code: str = Field(min_length=1, max_length=_CODE_MAX_LENGTH)
    username: str = Field(max_length=_USERNAME_BODY_MAX_LENGTH)
    password: str = Field(min_length=1, max_length=_PASSWORD_MAX_LENGTH)
    remember_device: bool = False
    device_name: str | None = Field(default=None, max_length=_DEVICE_NAME_MAX_LENGTH)
    platform: str | None = None
    device_id: str | None = Field(default=None, max_length=_DEVICE_ID_BODY_MAX_LENGTH)


def _no_store(response: JSONResponse) -> JSONResponse:
    response.headers["Cache-Control"] = _NO_STORE
    return response


def build_auth_register_router(
    register_service: InvitationRegisterService, login_service: LoginService
) -> APIRouter:
    router = APIRouter()

    @router.post("/api/v1/auth/register", include_in_schema=False)
    async def register(body: RegisterRequestBody, request: Request) -> JSONResponse:
        request_id = _request_id(request)
        try:
            result = await register_service.register(
                raw_code=body.code,
                username=body.username,
                password=body.password,
                client_key=client_rate_limit_key(request.scope),
            )
            if isinstance(result, Registered):
                credentials = LoginCredentials(
                    username=result.username,
                    password=body.password,
                    remember_device=body.remember_device,
                    device_name=normalize_device_name(body.device_name),
                    platform=normalize_platform(body.platform),
                    device_id=normalize_device_id(body.device_id),
                )
                success = await login_service.issue_session_for_new_user(
                    result.user_id, credentials
                )
                logger.info("auth.register: cuenta creada username=%s", result.username)
                return _no_store(JSONResponse(status_code=200, content=_login_success_body(success)))
        except DatabaseUnavailableError:
            # Mensaje fijo, nunca `str(exc)`: puede arrastrar el DSN.
            logger.error("auth.register: base de datos no disponible (request_id=%s)", request_id)
            return _database_unavailable_response(request_id)

        if isinstance(result, InvitationInvalid):
            return _no_store(
                problem_response(
                    status_code=400,
                    title="Invitación no válida",
                    code="auth.invitation_invalid",
                    detail="La invitación no es válida o ha caducado.",
                    request_id=request_id,
                )
            )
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
            return _no_store(response)
        if isinstance(result, UsernameInvalid):
            return _no_store(
                problem_response(
                    status_code=400,
                    title="Nombre de usuario no válido",
                    code="auth.username_invalid",
                    detail=result.reason,
                    request_id=request_id,
                )
            )
        if isinstance(result, UsernameTaken):
            return _no_store(
                problem_response(
                    status_code=409,
                    title="Nombre de usuario en uso",
                    code="auth.username_taken",
                    detail="Ese nombre de usuario ya está en uso.",
                    request_id=request_id,
                )
            )
        if isinstance(result, PasswordPolicyRejected):
            return _no_store(
                problem_response(
                    status_code=400,
                    title="Contraseña no válida",
                    code="auth.password_policy",
                    detail=result.reason,
                    request_id=request_id,
                )
            )
        assert isinstance(result, JournalUnavailableForRegister)  # `RegisterResult` no tiene otro caso
        response = problem_response(
            status_code=503,
            title="Servicio no disponible",
            code="journal.unavailable",
            detail="El diario de seguridad no está disponible: no se puede crear la cuenta ahora.",
            request_id=request_id,
            retry_after_s=_RETRY_AFTER_SECONDS,
        )
        response.headers[RETRY_AFTER_HEADER] = str(_RETRY_AFTER_SECONDS)
        return _no_store(response)

    return router
