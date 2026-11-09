"""`POST /api/v1/admin/users/{id}/owner-transfer` (M24a-6 S1b, spec m24a-users §7.1).

Exige `owner.transfer` **sin** `requires_recent_reauth`: la contraseña del cuerpo ya es la reautenticación. Se
verifica y sella `reauth_at` con `ReauthService` (el mismo código que `POST /auth/reauth`) **antes** de llamar al
servicio y fuera de su transacción (N5); un intento erróneo cuenta en el mismo limitador por usuario que reauth.
La lógica del traspaso vive en `identity/owner_transfer.py`; aquí sólo se traduce HTTP:

- `204` con `no-store`: el destino es el nuevo Owner y el actor es Admin.
- contraseña errónea: `403 auth.invalid_current_password`; la sesión NO se cierra.
- `NotOwner`: `403 auth.permission_denied`; destino inexistente o id mal formado: `404 users.not_found`.
- destino que no es Admin activo / es el propio actor: `409`.
- `503 journal.unavailable` (B1) o `503 unavailable` (base caída), ambos con `Retry-After`.

Nunca se registra la contraseña, ni su longitud, ni identificadores.
"""

from __future__ import annotations

import logging
from uuid import UUID

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field

from melora.identity.owner_transfer import (
    NotOwner,
    OwnerTransferred,
    OwnerTransferResult,
    OwnerTransferService,
    TargetIsSelf,
    TargetNotActiveAdmin,
    TargetNotFound,
)
from melora.identity.permissions import Permission
from melora.identity.reauth import Reauthenticated, ReauthService
from melora.identity.session_validation import AuthenticatedSession
from melora.interfaces.http.authentication import require_session
from melora.interfaces.http.capability import requires_permission
from melora.interfaces.http.problem_json import problem_response
from melora.interfaces.http.rate_limit import RETRY_AFTER_HEADER
from melora.interfaces.http.refresh_session_rate_limit import RefreshSessionRateLimiter
from melora.platform.errors import DatabaseUnavailableError

logger = logging.getLogger(__name__)

# Mismo tope que `/auth/reauth`: una contraseña más larga no pudo establecerse.
_PASSWORD_MAX_LENGTH = 256
_RETRY_AFTER_SECONDS = 5
_NO_STORE = {"Cache-Control": "no-store"}


class OwnerTransferRequestBody(BaseModel):
    """`current_password` nunca se recorta ni se normaliza."""

    current_password: str = Field(min_length=1, max_length=_PASSWORD_MAX_LENGTH)


def _request_id(request: Request) -> str | None:
    return getattr(request.state, "request_id", None)


def _not_found(request: Request) -> JSONResponse:
    response = problem_response(
        status_code=404,
        title="No encontrado",
        code="users.not_found",
        detail="El usuario no existe.",
        request_id=_request_id(request),
    )
    response.headers.update(_NO_STORE)
    return response


def _conflict(request: Request, *, code: str, detail: str) -> JSONResponse:
    response = problem_response(
        status_code=409, title="Conflicto", code=code, detail=detail, request_id=_request_id(request)
    )
    response.headers.update(_NO_STORE)
    return response


def _unavailable(request: Request, *, code: str, detail: str) -> JSONResponse:
    response = problem_response(
        status_code=503,
        title="Servicio no disponible",
        code=code,
        detail=detail,
        request_id=_request_id(request),
        retry_after_s=_RETRY_AFTER_SECONDS,
    )
    response.headers[RETRY_AFTER_HEADER] = str(_RETRY_AFTER_SECONDS)
    response.headers.update(_NO_STORE)
    return response


def _problem_for(result: OwnerTransferResult, request: Request) -> Response:
    if isinstance(result, NotOwner):
        response = problem_response(
            status_code=403,
            title="Prohibido",
            code="auth.permission_denied",
            detail="No tienes permiso para esta operación.",
            request_id=_request_id(request),
        )
        response.headers.update(_NO_STORE)
        return response
    if isinstance(result, TargetNotFound):
        return _not_found(request)
    if isinstance(result, TargetNotActiveAdmin):
        return _conflict(
            request,
            code="users.target_not_active_admin",
            detail="Sólo un Admin activo puede recibir el rol de Owner.",
        )
    if isinstance(result, TargetIsSelf):
        return _conflict(
            request, code="users.target_is_self", detail="No puedes traspasarte el rol a ti mismo."
        )
    return _unavailable(
        request,
        code="journal.unavailable",
        detail="El diario de seguridad no está disponible: no se puede traspasar el rol ahora.",
    )


def build_admin_owner_transfer_router(
    service: OwnerTransferService,
    reauth_service: ReauthService,
    reauth_rate_limiter: RefreshSessionRateLimiter,
) -> APIRouter:
    router = APIRouter()

    @router.post(
        "/api/v1/admin/users/{user_id}/owner-transfer",
        include_in_schema=False,
        status_code=204,
        **requires_permission(Permission.OWNER_TRANSFER),
    )
    async def transfer_owner(
        user_id: str,
        body: OwnerTransferRequestBody,
        request: Request,
        session: AuthenticatedSession = Depends(require_session),
    ) -> Response:
        request_id = _request_id(request)
        # Un id mal formado es "no existe", no un 422.
        try:
            target_id = UUID(user_id)
        except ValueError:
            return _not_found(request)

        # Cada intento cuesta una verificación de Argon2id: mismo limitador que `/auth/reauth`.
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
            response.headers.update(_NO_STORE)
            return response

        try:
            reauthenticated = await reauth_service.reauthenticate(
                user_id=session.user_id, session_id=session.session_id, password=body.current_password
            )
            if not isinstance(reauthenticated, Reauthenticated):
                logger.info("admin.users.owner_transfer: contraseña rechazada (request_id=%s)", request_id)
                response = problem_response(
                    status_code=403,
                    title="Contraseña actual incorrecta",
                    code="auth.invalid_current_password",
                    detail="La contraseña no es correcta.",
                    request_id=request_id,
                )
                response.headers.update(_NO_STORE)
                return response
            result = await service.transfer(
                actor_id=session.user_id, session_id=session.session_id, target_id=target_id
            )
        except DatabaseUnavailableError:
            logger.error("admin.users.owner_transfer: base de datos no disponible (request_id=%s)", request_id)
            return _unavailable(
                request,
                code="unavailable",
                detail="No se pudo completar la operación: la base de datos no está disponible.",
            )

        if isinstance(result, OwnerTransferred):
            logger.info("admin.users.owner_transfer: rol traspasado (request_id=%s)", request_id)
            return Response(status_code=204, headers=_NO_STORE)
        return _problem_for(result, request)

    return router
