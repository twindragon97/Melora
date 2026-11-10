"""`PUT /api/v1/admin/downloads/settings/max-parallel-jobs` (M24c-3 S4a, spec m24c-downloads §3.3).

Exige `downloads.settings.manage` (no `downloads.queue.manage`). La respuesta va `no-store` por
el prefijo `/api/v1/admin/downloads/` de `ResponseHeadersMiddleware`.
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse

from melora.acquisition.max_parallel_jobs import (
    MAX_PARALLEL_JOBS_LIMIT,
    MIN_PARALLEL_JOBS,
    MaxParallelJobs,
    MaxParallelJobsDeniedError,
    is_valid_max_parallel_jobs,
    max_parallel_jobs_body,
)
from melora.identity.permissions import Permission
from melora.identity.session_validation import AuthenticatedSession
from melora.interfaces.http.authentication import require_session
from melora.interfaces.http.authorization import PermissionDeniedError
from melora.interfaces.http.capability import requires_permission
from melora.interfaces.http.problem_json import problem_response
from melora.interfaces.http.routes.admin_downloads_queue import _database_unavailable_response
from melora.platform.errors import DatabaseUnavailableError

logger = logging.getLogger(__name__)


_NO_VALUE = object()


async def _requested_value(request: Request) -> object:
    """El `value` del cuerpo, o `_NO_VALUE` si el cuerpo no es JSON, no es un objeto o no trae la clave."""
    try:
        payload = await request.json()
    except ValueError:
        return _NO_VALUE
    return payload.get("value", _NO_VALUE) if isinstance(payload, dict) else _NO_VALUE


def build_admin_downloads_settings_router(max_parallel_jobs: MaxParallelJobs) -> APIRouter:
    router = APIRouter()

    @router.put(
        "/api/v1/admin/downloads/settings/max-parallel-jobs",
        include_in_schema=False,
        **requires_permission(Permission.DOWNLOADS_SETTINGS_MANAGE),
    )
    async def change_max_parallel_jobs(
        request: Request, session: AuthenticatedSession = Depends(require_session)
    ) -> JSONResponse:
        request_id = getattr(request.state, "request_id", None)
        value = await _requested_value(request)
        if value is _NO_VALUE:
            # Misma forma que el `422` de validación de FastAPI (`error_handlers`).
            return problem_response(
                status_code=422,
                title="Datos inválidos",
                code="validation_error",
                detail="Los datos enviados no son válidos.",
                request_id=request_id,
                extra={"errors": [{"field": "value", "code": "missing"}]},
            )
        if not is_valid_max_parallel_jobs(value):
            return problem_response(
                status_code=422,
                title="Datos inválidos",
                code="downloads.max_parallel_jobs_out_of_range",
                detail=f"value debe ser un entero entre {MIN_PARALLEL_JOBS} y {MAX_PARALLEL_JOBS_LIMIT}.",
                request_id=request_id,
            )
        try:
            current = await max_parallel_jobs.change(
                value=value,
                actor_user_id=session.user_id,
                actor_session_id=session.session_id,
            )
        except MaxParallelJobsDeniedError as exc:
            raise PermissionDeniedError(Permission.DOWNLOADS_SETTINGS_MANAGE) from exc
        except DatabaseUnavailableError as exc:
            # Solo la clase y el SQLSTATE de la causa: el mensaje del driver puede llevar datos.
            cause = exc.__cause__
            logger.error(
                "admin.downloads.settings.max_parallel_jobs: no se pudo aplicar ni auditar el cambio "
                "(request_id=%s, cause=%s, sqlstate=%s)",
                request_id,
                type(cause).__name__,
                getattr(getattr(cause, "orig", None), "sqlstate", None),
            )
            return _database_unavailable_response(request_id)
        return JSONResponse(status_code=200, content=max_parallel_jobs_body(current))

    return router
