"""`POST /api/v1/auth/login` (M3 §3): login del Owner, sin divulgación (§3.4).

Endpoint público de la lista cerrada de
`interfaces/http/public_endpoints.py` (ADR-0011 §6): AT-4 lo acepta sin
declarar capacidad, igual que el handshake.

Toda la lógica de negocio -- verificación de contraseña, coste de
verificación equivalente, retardo progresivo por cuenta y emisión de la
sesión -- vive en `identity/login.py`, que no importa nada de FastAPI. Este
módulo solo traduce HTTP: parseo del cuerpo con Pydantic, un único
`401 auth.invalid_credentials` para las tres causas de fallo (R1/R2 de
§3.4, ya indistinguibles en `LoginResult`) y `Cache-Control: no-store` en
toda respuesta de esta ruta -- el cuerpo lleva una credencial y ADR-0011 §1
solo fija `private` como valor por defecto, no como techo.
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, field_validator

from melora.identity.login import (
    LoginCredentials,
    LoginFailed,
    LoginService,
    LoginSuccess,
    normalize_device_id,
    normalize_device_name,
    normalize_platform,
)
from melora.interfaces.http.problem_json import problem_response
from melora.interfaces.http.rate_limit import RETRY_AFTER_HEADER
from melora.platform.errors import DatabaseUnavailableError

logger = logging.getLogger(__name__)

_USERNAME_MAX_LENGTH = 64
_PASSWORD_MAX_LENGTH = 256
_DEVICE_NAME_MAX_LENGTH = 64
# Tope del **cuerpo**, solo para acotar la memoria de una petición absurda.
# Deliberadamente mucho más alto que el que decide de verdad
# (`normalize_device_id`, 128): un identificador más largo del que este
# servidor entiende **no puede impedir iniciar sesión**. Con el tope
# semántico aquí, un cliente futuro con identificadores más largos recibía
# `422` y se quedaba fuera, cuando el servidor ya sabe tratar perfectamente
# el caso "sin identificador" -- lo ignora y sigue.
_DEVICE_ID_BODY_MAX_LENGTH = 4096

# §3.3: la especificación fija el código y el `code`, no un valor de
# `Retry-After` concreto para "base de datos no disponible". Se elige un
# margen corto; es una decisión de esta implementación, no del contrato.
_DATABASE_UNAVAILABLE_RETRY_AFTER_SECONDS = 5

_NO_STORE = "no-store"


class LoginRequestBody(BaseModel):
    """Cuerpo de `POST /api/v1/auth/login` (§3.1).

    `password` nunca se recorta ni se normaliza: un espacio final forma
    parte de la contraseña. `username` sí se recorta, y un resultado fuera
    de rango tras recortar es `422`, no un intento fallido -- es un error de
    forma, no de credenciales.
    """

    username: str
    password: str = Field(min_length=1, max_length=_PASSWORD_MAX_LENGTH)
    remember_device: bool = False
    device_name: str | None = Field(default=None, max_length=_DEVICE_NAME_MAX_LENGTH)
    platform: str | None = None
    # D-96: lo genera el cliente en su primer arranque. **Opcional por
    # obligación**, no por comodidad: ADR-0011 §5 prohíbe convertir un campo
    # opcional en obligatorio dentro de una mayor, así que un cliente que no
    # lo mande tiene que seguir entrando.
    device_id: str | None = Field(
        default=None, max_length=_DEVICE_ID_BODY_MAX_LENGTH
    )

    @field_validator("username")
    @classmethod
    def _username_trimmed_length(cls, value: str) -> str:
        trimmed = value.strip()
        if not (1 <= len(trimmed) <= _USERNAME_MAX_LENGTH):
            raise ValueError(
                f"username debe tener entre 1 y {_USERNAME_MAX_LENGTH} "
                "caracteres tras recortar espacios"
            )
        return trimmed


def _request_id(request: Request) -> str | None:
    return getattr(request.state, "request_id", None)


def _login_success_body(result: LoginSuccess) -> dict[str, object]:
    """M4 §7.1: cambio aditivo sobre M3 -- `refresh_token`/`refresh_expires_in`
    son nuevos, el resto del cuerpo no cambia.
    """
    return {
        "access_token": result.session.access_token,
        "token_type": "Bearer",
        "expires_in": result.session.expires_in,
        "refresh_token": result.session.refresh_token,
        "refresh_expires_in": result.session.refresh_expires_in,
        "session_id": str(result.session.session_id),
        "user": {
            "id": str(result.user.id),
            "username": result.user.username,
            "display_name": result.user.display_name,
            "credential_state": result.user.credential_state,
        },
    }


def _invalid_credentials_response(request_id: str | None) -> JSONResponse:
    response = problem_response(
        status_code=401,
        title="Credenciales incorrectas",
        code="auth.invalid_credentials",
        detail="El nombre de usuario o la contraseña no son correctos.",
        request_id=request_id,
    )
    response.headers["Cache-Control"] = _NO_STORE
    return response


def _database_unavailable_response(request_id: str | None) -> JSONResponse:
    response = problem_response(
        status_code=503,
        title="Servicio no disponible",
        code="unavailable",
        detail="No se pudo completar el login: la base de datos no está disponible.",
        request_id=request_id,
        retry_after_s=_DATABASE_UNAVAILABLE_RETRY_AFTER_SECONDS,
    )
    response.headers[RETRY_AFTER_HEADER] = str(_DATABASE_UNAVAILABLE_RETRY_AFTER_SECONDS)
    response.headers["Cache-Control"] = _NO_STORE
    return response


def build_auth_router(login_service: LoginService) -> APIRouter:
    """Construye el router de autenticación con el `LoginService` ya resuelto."""
    router = APIRouter()

    @router.post("/api/v1/auth/login", include_in_schema=False)
    async def login(body: LoginRequestBody, request: Request) -> JSONResponse:
        request_id = _request_id(request)
        credentials = LoginCredentials(
            username=body.username,
            password=body.password,
            remember_device=body.remember_device,
            device_name=normalize_device_name(body.device_name),
            platform=normalize_platform(body.platform),
            device_id=normalize_device_id(body.device_id),
        )

        try:
            result = await login_service.attempt_login(credentials)
        except DatabaseUnavailableError:
            # Mensaje fijo, nunca `str(exc)`: un error de SQLAlchemy puede
            # llevar el DSN, y el DSN lleva la contraseña del rol de base de
            # datos (`.claude/rules/security.md`).
            logger.error(
                "auth.login: base de datos no disponible (request_id=%s)", request_id
            )
            return _database_unavailable_response(request_id)

        if isinstance(result, LoginSuccess):
            # R6: el username enviado es diagnóstico útil para el operador;
            # nunca la contraseña, el hash ni el access token.
            logger.info("auth.login: sesión iniciada username=%s", credentials.username)
            response = JSONResponse(status_code=200, content=_login_success_body(result))
            response.headers["Cache-Control"] = _NO_STORE
            return response

        assert isinstance(result, LoginFailed)  # `LoginResult` no tiene un tercer caso
        logger.info(
            "auth.login: invalid_credentials username=%s", credentials.username
        )
        return _invalid_credentials_response(request_id)

    return router
