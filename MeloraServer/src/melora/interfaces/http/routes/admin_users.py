"""`GET /api/v1/admin/users` y `GET /api/v1/admin/users/{id}` (M24a-2 S2, spec m24a-users §3.3).

Solo lectura; ambas exigen `users.read`. La ficha trae la tabla `actions` ya
calculada con las reglas de `identity/permissions.py`, para que el cliente
pinte «deshabilitado con motivo» sin duplicarlas. El servidor las vuelve a
aplicar al ejecutar cada acción.

El correo viaja solo en la ficha, nunca en la lista.
"""

from __future__ import annotations

import logging
from uuid import UUID

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse

from melora.identity.permission_store import PermissionStore, UnknownUserError
from melora.identity.permissions import (
    Permission,
    Role,
    UserRef,
    compute_user_actions,
    revocable_permissions_for,
)
from melora.identity.session_validation import AuthenticatedSession
from melora.identity.user_directory import DirectoryUser, UserDirectory
from melora.interfaces.http.authentication import require_session
from melora.interfaces.http.capability import requires_permission
from melora.interfaces.http.problem_json import problem_response
from melora.interfaces.http.rate_limit import RETRY_AFTER_HEADER
from melora.platform.errors import DatabaseUnavailableError

logger = logging.getLogger(__name__)

_DATABASE_UNAVAILABLE_RETRY_AFTER_SECONDS = 5
_NO_STORE = {"Cache-Control": "no-store"}


def _request_id(request: Request) -> str | None:
    return getattr(request.state, "request_id", None)


def _user_body(user: DirectoryUser, actor_id: UUID) -> dict[str, object]:
    return {
        "user_id": str(user.id),
        "username": user.username,
        "display_name": user.display_name,
        "role": user.role.value,
        "status": "disabled" if user.is_disabled else "active",
        "last_seen_at": user.last_seen_at.isoformat() if user.last_seen_at else None,
        "avatar_version": user.avatar_version,
        "is_self": user.id == actor_id,
    }


def _unavailable(request: Request, operation: str) -> JSONResponse:
    # Sin identificadores en el log: pueden ser un `user_id`.
    logger.error("%s: base de datos no disponible (request_id=%s)", operation, _request_id(request))
    response = problem_response(
        status_code=503,
        title="Servicio no disponible",
        code="unavailable",
        detail="No se pudo completar la operación: la base de datos no está disponible.",
        request_id=_request_id(request),
        retry_after_s=_DATABASE_UNAVAILABLE_RETRY_AFTER_SECONDS,
    )
    response.headers[RETRY_AFTER_HEADER] = str(_DATABASE_UNAVAILABLE_RETRY_AFTER_SECONDS)
    return response


def _not_found(request: Request) -> JSONResponse:
    return problem_response(
        status_code=404,
        title="No encontrado",
        code="users.not_found",
        detail="El usuario no existe.",
        request_id=_request_id(request),
    )


def build_admin_users_router(
    directory: UserDirectory, permission_store: PermissionStore
) -> APIRouter:
    router = APIRouter()

    @router.get(
        "/api/v1/admin/users",
        include_in_schema=False,
        **requires_permission(Permission.USERS_READ),
    )
    async def list_users(
        request: Request, session: AuthenticatedSession = Depends(require_session)
    ) -> JSONResponse:
        try:
            users = await directory.list_users()
        except DatabaseUnavailableError:
            return _unavailable(request, "admin.users.list")
        return JSONResponse(
            content={"users": [_user_body(user, session.user_id) for user in users]},
            headers=_NO_STORE,
        )

    @router.get(
        "/api/v1/admin/users/{user_id}",
        include_in_schema=False,
        **requires_permission(Permission.USERS_READ),
    )
    async def get_user(
        user_id: str,
        request: Request,
        session: AuthenticatedSession = Depends(require_session),
    ) -> JSONResponse:
        # Un id mal formado es "no existe", no un 422: no distingue de uno ausente.
        try:
            target_id = UUID(user_id)
        except ValueError:
            return _not_found(request)

        try:
            detail = await directory.get_user(target_id)
            actor_effective = (
                await permission_store.load(session.user_id, Role(session.role))
            ).permissions
        except DatabaseUnavailableError:
            return _unavailable(request, "admin.users.get")
        except UnknownUserError:
            # El actor desapareció tras validar su sesión: igual que la guarda.
            return problem_response(
                status_code=403,
                title="Prohibido",
                code="auth.permission_denied",
                detail="No tienes permiso para esta operación.",
                request_id=_request_id(request),
            )
        if detail is None:
            return _not_found(request)

        target = detail.user
        actions = compute_user_actions(
            UserRef(id=session.user_id, role=Role(session.role)),
            actor_effective,
            UserRef(id=target.id, role=target.role),
            target_disabled=target.is_disabled,
        )
        body = _user_body(target, session.user_id) | {
            "created_at": target.created_at.isoformat(),
            "email": target.email,
            "revoked_permissions": sorted(p.value for p in detail.revoked_permissions),
            # Lo que ESTE actor podría retirar o devolver: se lista aunque
            # `edit_permissions` esté denegado (la interfaz lo pinta apagado).
            "revocable_permissions": sorted(
                p.value for p in revocable_permissions_for(actor_effective)
            ),
            "actions": {
                key: {"allowed": decision.allowed, "reason": decision.reason}
                for key, decision in actions.items()
            },
        }
        return JSONResponse(content=body, headers=_NO_STORE)

    return router
