"""`DELETE /api/v1/admin/users/{id}` (M24a-5 S3b, spec m24a-users §6.3).

Exige `users.delete` y reautenticación reciente (en ese orden: `auth.permission_denied`, luego
`auth.reauth_required`); la lógica vive en `identity/user_account_deletion.py`. Aquí sólo se traduce HTTP:

- `204` sin cuerpo: la cuenta y todo su estado privado ya no existen.
- id mal formado, desconocido o que el actor no podría ver: el mismo `404 users.not_found`.
- regla de objetivo o permiso: `403` con el motivo estable en `code`.
- `409 users.last_owner`: la función SQL rechazó borrar al último Owner; no se tocó nada.
- `500 users.delete_failed` sin `Retry-After`: la función SQL rechazó el borrado por integridad
  (`ME009`-`ME013`); no es transitorio, no se invita a reintentar.
- `503 journal.unavailable`: borrar es expansiva y el diario no está disponible; no se empezó (B1).
"""

from __future__ import annotations

import logging
from uuid import UUID

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse, Response

from melora.identity.permissions import Permission
from melora.identity.session_validation import AuthenticatedSession
from melora.identity.user_account_deletion import (
    ActionDenied,
    DeletionRefused,
    JournalUnavailable,
    LastOwner,
    TargetNotVisible,
    UserDeleted,
    UserDeletionResult,
    UserDeletionService,
)
from melora.interfaces.http.authentication import require_session
from melora.interfaces.http.capability import requires_recent_reauth
from melora.interfaces.http.problem_json import problem_response
from melora.interfaces.http.rate_limit import RETRY_AFTER_HEADER
from melora.platform.errors import DatabaseUnavailableError

logger = logging.getLogger(__name__)

_RETRY_AFTER_SECONDS = 5
_NO_STORE = {"Cache-Control": "no-store"}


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
    return response


def _problem_for(result: UserDeletionResult, request: Request) -> Response:
    if isinstance(result, TargetNotVisible):
        return _not_found(request)
    if isinstance(result, ActionDenied):
        return problem_response(
            status_code=403,
            title="Prohibido",
            code=result.reason,
            detail="No tienes permiso para esta operación.",
            request_id=_request_id(request),
        )
    if isinstance(result, LastOwner):
        return problem_response(
            status_code=409,
            title="Conflicto",
            code="users.last_owner",
            detail="No se puede borrar al último Owner.",
            request_id=_request_id(request),
        )
    if isinstance(result, DeletionRefused):
        # Sólo el SQLSTATE (fijo, de la función) y el request_id: sin identificadores. Sin
        # `Retry-After`: no es transitorio, reintentar fallará igual.
        logger.error(
            "admin.users.delete: borrado rechazado por la función SQL sqlstate=%s (request_id=%s)",
            result.sqlstate,
            _request_id(request),
        )
        return problem_response(
            status_code=500,
            title="Error interno",
            code="users.delete_failed",
            detail="No se pudo borrar la cuenta. Consulta los registros del servidor con el request_id indicado.",
            request_id=_request_id(request),
        )
    assert isinstance(result, JournalUnavailable)
    return _unavailable(
        request,
        code="journal.unavailable",
        detail="El diario de seguridad no está disponible: no se puede borrar la cuenta ahora.",
    )


def build_admin_user_delete_router(service: UserDeletionService) -> APIRouter:
    router = APIRouter()

    @router.delete(
        "/api/v1/admin/users/{user_id}",
        include_in_schema=False,
        status_code=204,
        **requires_recent_reauth(Permission.USERS_DELETE),
    )
    async def delete_user(
        user_id: str,
        request: Request,
        session: AuthenticatedSession = Depends(require_session),
    ) -> Response:
        # Un id mal formado es "no existe", no un 422: no distingue de uno ausente.
        try:
            target_id = UUID(user_id)
        except ValueError:
            return _not_found(request)
        try:
            result = await service.delete(
                actor_id=session.user_id, session_id=session.session_id, target_id=target_id
            )
        except DatabaseUnavailableError:
            # Sin identificadores en el log: pueden ser un `user_id`.
            logger.error("admin.users.delete: base de datos no disponible (request_id=%s)", _request_id(request))
            return _unavailable(
                request,
                code="unavailable",
                detail="No se pudo completar la operación: la base de datos no está disponible.",
            )

        if isinstance(result, UserDeleted):
            logger.info("admin.users.delete: cuenta borrada (request_id=%s)", _request_id(request))
            return Response(status_code=204, headers=_NO_STORE)
        return _problem_for(result, request)

    return router
