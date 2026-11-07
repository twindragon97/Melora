"""`POST /api/v1/invitations/preview` (M24a-3 S4, ADR-0039 §2): pública, sin sesión, sin efectos.

Siempre `200` con `{ valid: false }` (más `reason` si el código existe pero no vale) o
`{ valid: true, server_name?, offered_role, inviter_display_name }`. Nunca id, hash ni código.
El código viaja en el cuerpo, no en la ruta, y la respuesta es `no-store`. Límite: 10/min por IP (`app.py`).
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, ConfigDict, Field

from melora.identity.invitation_preview import InvitationPreviewService
from melora.interfaces.http.problem_json import problem_response
from melora.interfaces.http.rate_limit import RETRY_AFTER_HEADER
from melora.platform.errors import DatabaseUnavailableError

logger = logging.getLogger(__name__)

PREVIEW_PATH = "/api/v1/invitations/preview"
PREVIEW_RATE_LIMIT_PER_MINUTE = 10

_RETRY_AFTER_SECONDS = 5
_NO_STORE = {"Cache-Control": "no-store"}
# Un enlace entero cabe de sobra; `normalize_code` descarta lo que lo supere.
_CODE_BODY_LIMIT = 1024


class _PreviewBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: str = Field(max_length=_CODE_BODY_LIMIT)


def build_invitations_public_router(
    service: InvitationPreviewService, server_name: str | None
) -> APIRouter:
    router = APIRouter()

    @router.post(PREVIEW_PATH, include_in_schema=False)
    async def preview_invitation(body: _PreviewBody, request: Request) -> Response:
        try:
            result = await service.preview(body.code)
        except DatabaseUnavailableError:
            request_id = getattr(request.state, "request_id", None)
            logger.error("invitations.preview: base de datos no disponible (request_id=%s)", request_id)
            response = problem_response(
                status_code=503,
                title="Servicio no disponible",
                code="unavailable",
                detail="No se pudo completar la operación: la base de datos no está disponible.",
                request_id=request_id,
                retry_after_s=_RETRY_AFTER_SECONDS,
            )
            response.headers[RETRY_AFTER_HEADER] = str(_RETRY_AFTER_SECONDS)
            return response

        content: dict[str, object] = {"valid": result.valid}
        if result.reason is not None:
            content["reason"] = result.reason
        if result.valid:
            if server_name:
                content["server_name"] = server_name
            content["offered_role"] = result.offered_role.value  # type: ignore[union-attr]
            content["inviter_display_name"] = result.inviter_display_name
        return JSONResponse(headers=_NO_STORE, content=content)

    return router
