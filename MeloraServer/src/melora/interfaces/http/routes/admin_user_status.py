"""`POST /api/v1/admin/users/{id}/disable` y `/enable` (M24a-2 S3, spec m24a-users §3.3).

Exigen `users.manage`; la lógica (bloqueo N5, reglas de objetivo, sesiones, auditoría, diario) vive en
`identity/user_status_change.py`. Aquí sólo se traduce HTTP:

- id mal formado o desconocido, o un objetivo que el actor no podría ver: el mismo `404 users.not_found`.
- regla de objetivo o permiso: `403` con el motivo estable en `code`.
- desactivar a quien ya lo está, o reactivar a quien está activo: `409` (`users.target_disabled`,
  `users.target_not_disabled`); no es una prohibición sino un estado que no admite la acción.
- reactivar con el diario no disponible: `503 journal.unavailable` sin haber tocado nada (B1).
"""

from __future__ import annotations

import logging
from uuid import UUID

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse, Response

from melora.identity.permissions import (
    REASON_TARGET_DISABLED,
    REASON_TARGET_NOT_DISABLED,
    Permission,
)
from melora.identity.session_validation import AuthenticatedSession
from melora.identity.user_status_change import (
    ActionDenied,
    JournalUnavailableForEnable,
    StatusChanged,
    TargetNotVisible,
    UserStatusChangeResult,
    UserStatusService,
)
from melora.interfaces.http.authentication import require_session
from melora.interfaces.http.capability import requires_permission
from melora.interfaces.http.problem_json import problem_response
from melora.interfaces.http.rate_limit import RETRY_AFTER_HEADER
from melora.platform.errors import DatabaseUnavailableError

logger = logging.getLogger(__name__)

_RETRY_AFTER_SECONDS = 5
_NO_STORE = {"Cache-Control": "no-store"}
_CONFLICT_REASONS = frozenset({REASON_TARGET_DISABLED, REASON_TARGET_NOT_DISABLED})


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


def _problem_for(result: UserStatusChangeResult, request: Request) -> Response:
    if isinstance(result, TargetNotVisible):
        return _not_found(request)
    if isinstance(result, ActionDenied):
        conflict = result.reason in _CONFLICT_REASONS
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
    assert isinstance(result, JournalUnavailableForEnable)
    response = problem_response(
        status_code=503,
        title="Servicio no disponible",
        code="journal.unavailable",
        detail="El diario de seguridad no está disponible: no se puede reactivar la cuenta ahora.",
        request_id=_request_id(request),
        retry_after_s=_RETRY_AFTER_SECONDS,
    )
    response.headers[RETRY_AFTER_HEADER] = str(_RETRY_AFTER_SECONDS)
    return response


def build_admin_user_status_router(service: UserStatusService) -> APIRouter:
    router = APIRouter()

    async def _run(
        user_id: str, request: Request, session: AuthenticatedSession, *, disable: bool
    ) -> Response:
        # Un id mal formado es "no existe", no un 422: no distingue de uno ausente.
        try:
            target_id = UUID(user_id)
        except ValueError:
            return _not_found(request)

        operation = service.disable if disable else service.enable
        try:
            result = await operation(
                actor_id=session.user_id, session_id=session.session_id, target_id=target_id
            )
        except DatabaseUnavailableError:
            return _unavailable(request, "admin.users.disable" if disable else "admin.users.enable")

        if isinstance(result, StatusChanged):
            logger.info(
                "admin.users.%s: cuenta %s (request_id=%s)",
                "disable" if disable else "enable",
                "desactivada" if disable else "reactivada",
                _request_id(request),
            )
            return Response(status_code=204, headers=_NO_STORE)
        return _problem_for(result, request)

    @router.post(
        "/api/v1/admin/users/{user_id}/disable",
        include_in_schema=False,
        **requires_permission(Permission.USERS_MANAGE),
    )
    async def disable_user(
        user_id: str,
        request: Request,
        session: AuthenticatedSession = Depends(require_session),
    ) -> Response:
        return await _run(user_id, request, session, disable=True)

    @router.post(
        "/api/v1/admin/users/{user_id}/enable",
        include_in_schema=False,
        **requires_permission(Permission.USERS_MANAGE),
    )
    async def enable_user(
        user_id: str,
        request: Request,
        session: AuthenticatedSession = Depends(require_session),
    ) -> Response:
        return await _run(user_id, request, session, disable=False)

    return router
