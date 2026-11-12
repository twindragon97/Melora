"""`PUT|DELETE /api/v1/admin/downloads/jobs/{job_id}/priority` (M24c-7 S8d, spec m24c-downloads §7.3).

Exige `downloads.queue.manage`. La respuesta va `no-store` por el prefijo `/api/v1/admin/downloads/`
de `ResponseHeadersMiddleware`. Un `job_id` que no es un UUID sale como el mismo 404 que un job
inexistente, para no distinguir ni revelar nada.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Awaitable, Callable

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse

from melora.acquisition.job_priority import (
    JobNotFoundError,
    JobNotQueuedError,
    JobPriority,
    JobPriorityDeniedError,
    JobPriorityResult,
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

_PRIORITY_PATH = "/api/v1/admin/downloads/jobs/{job_id}/priority"


def build_admin_downloads_job_priority_router(
    job_priority: JobPriority, *, on_changed: Callable[[], None] | None
) -> APIRouter:
    router = APIRouter()

    async def apply(
        request: Request,
        raw_job_id: str,
        session: AuthenticatedSession,
        change: Callable[..., Awaitable[JobPriorityResult]],
    ) -> JSONResponse:
        request_id = getattr(request.state, "request_id", None)
        not_found = problem_response(
            status_code=404,
            title="No encontrado",
            code="downloads.job_not_found",
            detail="La descarga no existe.",
            request_id=request_id,
        )
        try:
            job_id = uuid.UUID(raw_job_id)
        except ValueError:
            return not_found
        try:
            result = await change(
                actor_user_id=session.user_id, actor_session_id=session.session_id, job_id=job_id
            )
        except JobNotFoundError:
            return not_found
        except JobNotQueuedError:
            return problem_response(
                status_code=409,
                title="Conflicto",
                code="downloads.job_not_queued",
                detail="La descarga ya no está en cola.",
                request_id=request_id,
            )
        except JobPriorityDeniedError as exc:
            raise PermissionDeniedError(Permission.DOWNLOADS_QUEUE_MANAGE) from exc
        except DatabaseUnavailableError as exc:
            # Solo la clase y el SQLSTATE de la causa: el mensaje del driver puede llevar datos.
            cause = exc.__cause__
            logger.error(
                "admin.downloads.job_priority: no se pudo aplicar ni auditar el cambio "
                "(request_id=%s, cause=%s, sqlstate=%s)",
                request_id,
                type(cause).__name__,
                getattr(getattr(cause, "orig", None), "sqlstate", None),
            )
            return _database_unavailable_response(request_id)
        # El trigger de M19 no vigila `admin_priority`: se marca el hub tras el COMMIT del servicio.
        if on_changed is not None:
            on_changed()
        return JSONResponse(
            status_code=200, content={"job_id": str(result.job_id), "prioritised": result.prioritised}
        )

    @router.put(_PRIORITY_PATH, include_in_schema=False, **requires_permission(Permission.DOWNLOADS_QUEUE_MANAGE))
    async def set_priority(
        request: Request, job_id: str, session: AuthenticatedSession = Depends(require_session)
    ) -> JSONResponse:
        return await apply(request, job_id, session, job_priority.set)

    @router.delete(
        _PRIORITY_PATH, include_in_schema=False, **requires_permission(Permission.DOWNLOADS_QUEUE_MANAGE)
    )
    async def clear_priority(
        request: Request, job_id: str, session: AuthenticatedSession = Depends(require_session)
    ) -> JSONResponse:
        return await apply(request, job_id, session, job_priority.clear)

    return router
