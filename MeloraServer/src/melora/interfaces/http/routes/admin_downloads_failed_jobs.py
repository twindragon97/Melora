"""`POST /api/v1/admin/downloads/failed-jobs/retry` (M24c-6 S7f, spec m24c-downloads §6.2 y §6.3.1).

Exige `downloads.queue.manage`. La respuesta va `no-store` por el prefijo `/api/v1/admin/downloads/`
de `ResponseHeadersMiddleware`. Perder la carrera de creacion sin job vivo (transitorio) sale como
`DatabaseUnavailableError`, que se traduce a 503.
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, StrictInt

from melora.acquisition.failed_jobs_retry import FailedJobsRetry, FailedJobsRetryDeniedError
from melora.acquisition.failed_jobs_selection import RetryCountChangedError, RetryTooManyError
from melora.identity.permissions import Permission
from melora.identity.session_validation import AuthenticatedSession
from melora.interfaces.http.authentication import require_session
from melora.interfaces.http.authorization import PermissionDeniedError
from melora.interfaces.http.capability import requires_permission
from melora.interfaces.http.problem_json import problem_response
from melora.interfaces.http.routes.admin_downloads_queue import _database_unavailable_response
from melora.platform.errors import DatabaseUnavailableError

logger = logging.getLogger(__name__)


class _RetryFailedJobsBody(BaseModel):
    #: Los fallidos reintentables que el admin vio al confirmar; el servidor lo contrasta al bloquear.
    expected: StrictInt = Field(ge=0)


def build_admin_downloads_failed_jobs_router(failed_jobs_retry: FailedJobsRetry) -> APIRouter:
    router = APIRouter()

    @router.post(
        "/api/v1/admin/downloads/failed-jobs/retry",
        include_in_schema=False,
        **requires_permission(Permission.DOWNLOADS_QUEUE_MANAGE),
    )
    async def retry_failed_jobs(
        request: Request,
        body: _RetryFailedJobsBody,
        session: AuthenticatedSession = Depends(require_session),
    ) -> JSONResponse:
        request_id = getattr(request.state, "request_id", None)
        try:
            result = await failed_jobs_retry.retry(
                actor_user_id=session.user_id,
                actor_session_id=session.session_id,
                expected=body.expected,
            )
        except RetryCountChangedError as exc:
            return problem_response(
                status_code=409,
                title="Conflicto",
                code="downloads.retry_count_changed",
                detail="El número de descargas fallidas reintentables ha cambiado.",
                request_id=request_id,
                extra={"retryable_failed": exc.retryable_failed},
            )
        except RetryTooManyError:
            return problem_response(
                status_code=422,
                title="Datos inválidos",
                code="downloads.retry_too_many",
                detail="Hay demasiadas descargas fallidas para reintentarlas de una vez.",
                request_id=request_id,
            )
        except FailedJobsRetryDeniedError as exc:
            raise PermissionDeniedError(Permission.DOWNLOADS_QUEUE_MANAGE) from exc
        except DatabaseUnavailableError as exc:
            # Solo la clase y el SQLSTATE de la causa: el mensaje del driver puede llevar datos.
            cause = exc.__cause__
            logger.error(
                "admin.downloads.failed_jobs.retry: no se pudo aplicar ni auditar el reintento "
                "(request_id=%s, cause=%s, sqlstate=%s)",
                request_id,
                type(cause).__name__,
                getattr(getattr(cause, "orig", None), "sqlstate", None),
            )
            return _database_unavailable_response(request_id)
        return JSONResponse(
            status_code=200,
            content={"retried_jobs": result.retried_jobs, "requesters": result.requesters},
        )

    return router
