"""`POST /api/v1/admin/users/{id}/credential-reset` (M24a-4 S1b, spec m24a-users §5.3).

Exige `users.manage` y reautenticación reciente (en ese orden: `auth.permission_denied`, luego
`auth.reauth_required`); la lógica vive en `identity/credential_reset_issue.py`. Aquí sólo se traduce HTTP:

- `201 { link, code, expires_at, link_uses_public_url }`: la única vez que sale el código, por eso `no-store`.
- id mal formado, inexistente o que el actor no podría ver: el mismo `404 users.not_found`.
- regla de objetivo o permiso: `403` con el motivo estable en `code`; objetivo desactivado: `409 users.target_disabled`.
- `400 credential_reset.base_url_invalid`: sin `MELORA_PUBLIC_URL`, la base del cliente no valida.
- `503 journal.unavailable`: el diario no está disponible; no se insertó nada.
"""

from __future__ import annotations

import logging
from uuid import UUID

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, ConfigDict, Field

from melora.identity.credential_reset_issue import (
    CredentialResetIssued,
    CredentialResetIssueResult,
    CredentialResetIssueService,
)
from melora.identity.invitation_create import BaseUrlInvalid
from melora.identity.permissions import REASON_TARGET_DISABLED, Permission
from melora.identity.session_validation import AuthenticatedSession
from melora.identity.user_status_change import ActionDenied, TargetNotVisible
from melora.interfaces.http.authentication import require_session
from melora.interfaces.http.capability import requires_recent_reauth
from melora.interfaces.http.problem_json import problem_response
from melora.interfaces.http.rate_limit import RETRY_AFTER_HEADER
from melora.platform.errors import DatabaseUnavailableError

logger = logging.getLogger(__name__)

_RETRY_AFTER_SECONDS = 5
_NO_STORE = {"Cache-Control": "no-store"}
# Holgura sobre `MAX_LINK_BASE_LENGTH`: la validación fina es de `link_base`; esto sólo acota el cuerpo.
_CLIENT_BASE_URL_BODY_LIMIT = 4096


class _IssueBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    client_base_url: str = Field(max_length=_CLIENT_BASE_URL_BODY_LIMIT)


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


def _unavailable(request: Request) -> JSONResponse:
    # Sin identificadores en el log: pueden ser un `user_id`.
    logger.error(
        "admin.users.credential_reset: base de datos no disponible (request_id=%s)", _request_id(request)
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


def _problem_for(result: CredentialResetIssueResult, request: Request) -> Response:
    if isinstance(result, TargetNotVisible):
        return _not_found(request)
    if isinstance(result, ActionDenied):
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
    if isinstance(result, BaseUrlInvalid):
        return problem_response(
            status_code=400,
            title="Petición inválida",
            code="credential_reset.base_url_invalid",
            detail="La dirección base del enlace no es válida.",
            request_id=_request_id(request),
        )
    response = problem_response(
        status_code=503,
        title="Servicio no disponible",
        code="journal.unavailable",
        detail="El diario de seguridad no está disponible: no se puede emitir el reset ahora.",
        request_id=_request_id(request),
        retry_after_s=_RETRY_AFTER_SECONDS,
    )
    response.headers[RETRY_AFTER_HEADER] = str(_RETRY_AFTER_SECONDS)
    return response


def build_admin_credential_reset_router(service: CredentialResetIssueService) -> APIRouter:
    router = APIRouter()

    @router.post(
        "/api/v1/admin/users/{user_id}/credential-reset",
        include_in_schema=False,
        status_code=201,
        **requires_recent_reauth(Permission.USERS_MANAGE),
    )
    async def issue_credential_reset(
        user_id: str,
        body: _IssueBody,
        request: Request,
        session: AuthenticatedSession = Depends(require_session),
    ) -> Response:
        # Un id mal formado es "no existe", no un 422: no distingue de uno ausente.
        try:
            target_id = UUID(user_id)
        except ValueError:
            return _not_found(request)
        try:
            result = await service.issue(
                actor_id=session.user_id,
                session_id=session.session_id,
                target_id=target_id,
                client_base_url=body.client_base_url,
            )
        except DatabaseUnavailableError:
            return _unavailable(request)

        if not isinstance(result, CredentialResetIssued):
            return _problem_for(result, request)
        # Ni el código ni el enlace ni el usuario al registro: sólo el hecho.
        logger.info("admin.users.credential_reset: reset emitido (request_id=%s)", _request_id(request))
        return JSONResponse(
            status_code=201,
            headers=_NO_STORE,
            content={
                "link": result.link,
                "code": result.code,
                "expires_at": result.expires_at.isoformat(),
                "link_uses_public_url": result.link_uses_public_url,
            },
        )

    return router
