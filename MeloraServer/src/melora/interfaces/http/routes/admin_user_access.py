"""`PUT /api/v1/admin/users/{id}/role` y `/permissions` (M24a-2 S4, spec m24a-users §3.3).

La lógica (bloqueo N5, reglas de objetivo, auditoría, diario) vive en `identity/user_access_change.py`. Aquí sólo
se traduce HTTP:

- id mal formado, desconocido, o un objetivo que el actor no podría ver: el mismo `404 users.not_found`.
- rol que no se puede asignar (`owner` o una cadena desconocida) y permiso fuera del conjunto retirable (o
  desconocido): `400` con el motivo estable en `code`.
- regla de objetivo o permiso ausente (incluido `users.permission_not_held`): `403`.
- objetivo desactivado: `409 users.target_disabled`.
- expansiva con el diario no disponible: `503 journal.unavailable` sin haber escrito nada (B1).
"""

from __future__ import annotations

import logging
from uuid import UUID

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, ConfigDict

from melora.identity.permissions import (
    CATALOGUE_VALUES,
    REASON_PERMISSION_NOT_REVOCABLE,
    REASON_ROLE_NOT_ASSIGNABLE,
    REASON_TARGET_DISABLED,
    Permission,
    Role,
)
from melora.identity.session_validation import AuthenticatedSession
from melora.identity.user_access_change import (
    AccessChanged,
    JournalUnavailableForExpansion,
    UserAccessChangeResult,
    UserAccessService,
)
from melora.identity.user_status_change import ActionDenied, TargetNotVisible
from melora.interfaces.http.authentication import require_session
from melora.interfaces.http.capability import requires_permission
from melora.interfaces.http.problem_json import problem_response
from melora.interfaces.http.rate_limit import RETRY_AFTER_HEADER
from melora.platform.errors import DatabaseUnavailableError

logger = logging.getLogger(__name__)

_RETRY_AFTER_SECONDS = 5
_NO_STORE = {"Cache-Control": "no-store"}
_BAD_REQUEST_REASONS = frozenset({REASON_ROLE_NOT_ASSIGNABLE, REASON_PERMISSION_NOT_REVOCABLE})


class _RoleBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role: str


class _PermissionsBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    revoked: list[str]


def _request_id(request: Request) -> str | None:
    return getattr(request.state, "request_id", None)


def _not_found(request: Request) -> JSONResponse:
    return problem_response(
        status_code=404,
        title="No encontrado",
        code="users.not_found",
        detail="El usuario no existe.",
        request_id=_request_id(request),
    )


def _bad_request(request: Request, code: str, detail: str) -> JSONResponse:
    return problem_response(
        status_code=400,
        title="Petición inválida",
        code=code,
        detail=detail,
        request_id=_request_id(request),
    )


def _unavailable(request: Request, operation: str) -> JSONResponse:
    # Sin identificadores en el log: pueden ser un `user_id`.
    logger.error("%s: base de datos no disponible (request_id=%s)", operation, _request_id(request))
    response = problem_response(
        status_code=503,
        title="Servicio no disponible",
        code="unavailable",
        detail="No se pudo completar la operación: la base de datos no está disponible.",
        request_id=_request_id(request),
        retry_after_s=_RETRY_AFTER_SECONDS,
    )
    response.headers[RETRY_AFTER_HEADER] = str(_RETRY_AFTER_SECONDS)
    return response


def _problem_for(result: UserAccessChangeResult, request: Request) -> Response:
    if isinstance(result, TargetNotVisible):
        return _not_found(request)
    if isinstance(result, ActionDenied):
        if result.reason in _BAD_REQUEST_REASONS:
            return _bad_request(request, result.reason, "Lo pedido no se puede asignar o retirar.")
        conflict = result.reason == REASON_TARGET_DISABLED
        return problem_response(
            status_code=409 if conflict else 403,
            title="Conflicto" if conflict else "Prohibido",
            code=result.reason,
            detail=(
                "La cuenta no está en un estado que admita esta acción."
                if conflict
                else "No tienes permiso para esta operación."
            ),
            request_id=_request_id(request),
        )
    assert isinstance(result, JournalUnavailableForExpansion)
    response = problem_response(
        status_code=503,
        title="Servicio no disponible",
        code="journal.unavailable",
        detail="El diario de seguridad no está disponible: no se puede ampliar el acceso ahora.",
        request_id=_request_id(request),
        retry_after_s=_RETRY_AFTER_SECONDS,
    )
    response.headers[RETRY_AFTER_HEADER] = str(_RETRY_AFTER_SECONDS)
    return response


def build_admin_user_access_router(service: UserAccessService) -> APIRouter:
    router = APIRouter()

    def _finish(result: UserAccessChangeResult, request: Request, operation: str) -> Response:
        if isinstance(result, AccessChanged):
            logger.info(
                "%s: %s (request_id=%s)",
                operation,
                "aplicado" if result.changed else "sin cambios",
                _request_id(request),
            )
            return Response(status_code=204, headers=_NO_STORE)
        return _problem_for(result, request)

    @router.put(
        "/api/v1/admin/users/{user_id}/role",
        include_in_schema=False,
        **requires_permission(Permission.USERS_ROLES_ASSIGN),
    )
    async def change_role(
        user_id: str,
        body: _RoleBody,
        request: Request,
        session: AuthenticatedSession = Depends(require_session),
    ) -> Response:
        try:
            target_id = UUID(user_id)
        except ValueError:
            return _not_found(request)
        try:
            new_role = Role(body.role)
        except ValueError:
            return _bad_request(
                request, REASON_ROLE_NOT_ASSIGNABLE, "Ese rol no existe o no se puede asignar."
            )
        try:
            result = await service.change_role(
                actor_id=session.user_id,
                session_id=session.session_id,
                target_id=target_id,
                new_role=new_role,
            )
        except DatabaseUnavailableError:
            return _unavailable(request, "admin.users.role")
        return _finish(result, request, "admin.users.role")

    @router.put(
        "/api/v1/admin/users/{user_id}/permissions",
        include_in_schema=False,
        **requires_permission(Permission.USERS_MANAGE),
    )
    async def change_permissions(
        user_id: str,
        body: _PermissionsBody,
        request: Request,
        session: AuthenticatedSession = Depends(require_session),
    ) -> Response:
        try:
            target_id = UUID(user_id)
        except ValueError:
            return _not_found(request)
        if not set(body.revoked) <= CATALOGUE_VALUES:
            return _bad_request(
                request, REASON_PERMISSION_NOT_REVOCABLE, "Ese permiso no se puede retirar."
            )
        try:
            result = await service.change_permissions(
                actor_id=session.user_id,
                session_id=session.session_id,
                target_id=target_id,
                revoked=frozenset(Permission(value) for value in body.revoked),
            )
        except DatabaseUnavailableError:
            return _unavailable(request, "admin.users.permissions")
        return _finish(result, request, "admin.users.permissions")

    return router
