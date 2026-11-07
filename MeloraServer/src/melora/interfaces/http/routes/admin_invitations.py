"""`/api/v1/admin/invitations` (M24a-3 S3a/S3b, spec m24a-users §4.3).

Exige `invitations.manage`; la lógica vive en `identity/invitation_create.py` e `invitation_manage.py`.
Aquí sólo se traduce HTTP. `GET` lista las pendientes (`no-store`, sin código) y `DELETE /{id}` las revoca:
`204`, o `404 invitations.not_found` (inexistente, no pendiente o ajena a un Admin: el mismo caso).

`POST`:

- `201 { id, code, link, expires_at, role, link_uses_public_url }`: la única vez que sale el código, por eso
  `Cache-Control: no-store`.
- `403 invitations.role_not_offerable`: `admin` sólo lo ofrece el Owner.
- `400 invitations.base_url_invalid`: sin `MELORA_PUBLIC_URL`, la base del cliente no valida.
- `503 journal.unavailable`: el diario no está disponible; no se insertó nada.
"""

from __future__ import annotations

import logging
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, ConfigDict, Field

from melora.identity.invitation_create import (
    BaseUrlInvalid,
    InvitationCreated,
    InvitationCreateService,
    RoleNotOfferable,
)
from melora.identity.invitation_manage import InvitationManageService
from melora.identity.permissions import Permission, Role
from melora.identity.session_validation import AuthenticatedSession
from melora.interfaces.http.authentication import require_session
from melora.interfaces.http.capability import requires_permission
from melora.interfaces.http.problem_json import problem_response
from melora.interfaces.http.rate_limit import RETRY_AFTER_HEADER
from melora.platform.errors import DatabaseUnavailableError

logger = logging.getLogger(__name__)

_RETRY_AFTER_SECONDS = 5
_NO_STORE = {"Cache-Control": "no-store"}
# Holgura sobre `MAX_LINK_BASE_LENGTH`: la validación fina es de `link_base`; esto sólo acota el cuerpo.
_CLIENT_BASE_URL_BODY_LIMIT = 4096


class _CreateInvitationBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role: Literal["listener", "admin"]
    expires_in_days: Literal[1, 7, 30]
    client_base_url: str = Field(max_length=_CLIENT_BASE_URL_BODY_LIMIT)


def _request_id(request: Request) -> str | None:
    return getattr(request.state, "request_id", None)


def _unavailable(request: Request, operation: str) -> JSONResponse:
    logger.error(
        "admin.invitations.%s: base de datos no disponible (request_id=%s)", operation, _request_id(request)
    )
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


def _problem_for(result: object, request: Request) -> Response:
    if isinstance(result, RoleNotOfferable):
        return problem_response(
            status_code=403,
            title="Prohibido",
            code="invitations.role_not_offerable",
            detail="No puedes ofrecer ese rol en una invitación.",
            request_id=_request_id(request),
        )
    if isinstance(result, BaseUrlInvalid):
        return problem_response(
            status_code=400,
            title="Petición inválida",
            code="invitations.base_url_invalid",
            detail="La dirección base del enlace no es válida.",
            request_id=_request_id(request),
        )
    response = problem_response(
        status_code=503,
        title="Servicio no disponible",
        code="journal.unavailable",
        detail="El diario de seguridad no está disponible: no se puede crear la invitación ahora.",
        request_id=_request_id(request),
        retry_after_s=_RETRY_AFTER_SECONDS,
    )
    response.headers[RETRY_AFTER_HEADER] = str(_RETRY_AFTER_SECONDS)
    return response


def _not_found(request: Request) -> JSONResponse:
    return problem_response(
        status_code=404,
        title="No encontrado",
        code="invitations.not_found",
        detail="La invitación no existe o ya no está pendiente.",
        request_id=_request_id(request),
    )


def build_admin_invitations_router(
    service: InvitationCreateService, manage_service: InvitationManageService
) -> APIRouter:
    router = APIRouter()

    @router.get(
        "/api/v1/admin/invitations",
        include_in_schema=False,
        **requires_permission(Permission.INVITATIONS_MANAGE),
    )
    async def list_invitations(
        request: Request,
        session: AuthenticatedSession = Depends(require_session),
    ) -> Response:
        try:
            pending = await manage_service.list_pending(actor_id=session.user_id)
        except DatabaseUnavailableError:
            return _unavailable(request, "list")
        return JSONResponse(
            headers=_NO_STORE,
            content={
                "invitations": [
                    {
                        "id": str(item.id),
                        "role": item.role.value,
                        "created_by": {
                            "user_id": str(item.created_by_user_id),
                            "display_name": item.created_by_display_name,
                        },
                        "created_at": item.created_at.isoformat(),
                        "expires_at": item.expires_at.isoformat(),
                        "link_base_url": item.link_base_url,
                    }
                    for item in pending
                ]
            },
        )

    @router.delete(
        "/api/v1/admin/invitations/{invitation_id}",
        include_in_schema=False,
        status_code=204,
        **requires_permission(Permission.INVITATIONS_MANAGE),
    )
    async def revoke_invitation(
        invitation_id: str,
        request: Request,
        session: AuthenticatedSession = Depends(require_session),
    ) -> Response:
        try:
            parsed_id = UUID(invitation_id)
        except ValueError:
            return _not_found(request)
        try:
            revoked = await manage_service.revoke(
                actor_id=session.user_id, session_id=session.session_id, invitation_id=parsed_id
            )
        except DatabaseUnavailableError:
            return _unavailable(request, "revoke")
        if not revoked:
            return _not_found(request)
        logger.info("admin.invitations.revoke: invitación revocada (request_id=%s)", _request_id(request))
        return Response(status_code=204)

    @router.post(
        "/api/v1/admin/invitations",
        include_in_schema=False,
        status_code=201,
        **requires_permission(Permission.INVITATIONS_MANAGE),
    )
    async def create_invitation(
        body: _CreateInvitationBody,
        request: Request,
        session: AuthenticatedSession = Depends(require_session),
    ) -> Response:
        try:
            result = await service.create(
                actor_id=session.user_id,
                session_id=session.session_id,
                role=Role(body.role),
                expires_in_days=body.expires_in_days,
                client_base_url=body.client_base_url,
            )
        except DatabaseUnavailableError:
            return _unavailable(request, "create")

        if not isinstance(result, InvitationCreated):
            return _problem_for(result, request)
        # Ni el código ni el enlace al registro: sólo el hecho.
        logger.info("admin.invitations.create: invitación creada (request_id=%s)", _request_id(request))
        return JSONResponse(
            status_code=201,
            headers=_NO_STORE,
            content={
                "id": str(result.id),
                "code": result.code,
                "link": result.link,
                "expires_at": result.expires_at.isoformat(),
                "role": result.role.value,
                "link_uses_public_url": result.link_uses_public_url,
            },
        )

    return router
