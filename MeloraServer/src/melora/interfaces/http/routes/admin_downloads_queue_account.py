"""`GET /api/v1/admin/downloads/queue/accounts/{user_id}` (M24c-4 S5a, spec m24c-downloads §4.2).

Ficha de una cuenta en la cola de admin: sus jobs vivos (Downloading y Queued) con carátula
firmada para la sesión del admin. Exige `downloads.queue.read`; va `no-store` por prefijo.
El registro del interés por la cuenta y el tiempo real son otra pieza (S5b/S5c).
"""

from __future__ import annotations

import logging
import uuid

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse

from melora.acquisition.admin_queue_account import AdminAccountQueueReader, admin_account_queue_body
from melora.identity.permissions import Permission
from melora.identity.session_validation import AuthenticatedSession
from melora.interfaces.http.artwork_serving import ArtworkServing, touch_task_of
from melora.interfaces.http.authentication import require_session
from melora.interfaces.http.capability import requires_permission
from melora.interfaces.http.problem_json import problem_response
from melora.interfaces.http.rate_limit import RETRY_AFTER_HEADER
from melora.platform.errors import DatabaseUnavailableError
from melora.realtime.progress_cache import ProgressCache

logger = logging.getLogger(__name__)

_DATABASE_UNAVAILABLE_RETRY_AFTER_SECONDS = 5


def _database_unavailable_response(request_id: str | None) -> JSONResponse:
    response = problem_response(
        status_code=503,
        title="Servicio no disponible",
        code="unavailable",
        detail="No se pudo completar la operación: la base de datos no está disponible.",
        request_id=request_id,
        retry_after_s=_DATABASE_UNAVAILABLE_RETRY_AFTER_SECONDS,
    )
    response.headers[RETRY_AFTER_HEADER] = str(_DATABASE_UNAVAILABLE_RETRY_AFTER_SECONDS)
    return response


def build_admin_downloads_queue_account_router(
    reader: AdminAccountQueueReader,
    progress_cache: ProgressCache | None = None,
    artwork: ArtworkServing | None = None,
) -> APIRouter:
    router = APIRouter()

    @router.get(
        "/api/v1/admin/downloads/queue/accounts/{user_id}",
        include_in_schema=False,
        **requires_permission(Permission.DOWNLOADS_QUEUE_READ),
    )
    async def get_queue_account(
        request: Request,
        user_id: str,
        session: AuthenticatedSession = Depends(require_session),
    ) -> JSONResponse:
        request_id = getattr(request.state, "request_id", None)
        try:
            account_id = uuid.UUID(user_id)
        except ValueError:
            return _not_found(request_id)
        try:
            detail = await reader.read(account_id)
            if detail is None:
                return _not_found(request_id)
            track_ids = list(dict.fromkeys(job.track_id for job in detail.jobs))
            # Sin pistas no hace falta firmante: la petición no depende del llavero.
            request_artwork = (
                await artwork.load(session, track_ids=track_ids, wait_for_thumbnails=False)
                if artwork is not None and track_ids
                else None
            )
        except DatabaseUnavailableError:
            logger.error(
                "admin.downloads.queue.account: base de datos no disponible (request_id=%s)", request_id
            )
            return _database_unavailable_response(request_id)
        body = admin_account_queue_body(
            detail,
            progress_cache=progress_cache,
            artwork_of=lambda track_id: None
            if request_artwork is None
            else request_artwork.track_artwork(track_id),
        )
        return JSONResponse(content=body, background=touch_task_of(artwork, request_artwork))

    return router


def _not_found(request_id: str | None) -> JSONResponse:
    return problem_response(
        status_code=404,
        title="No encontrado",
        code="users.not_found",
        detail="El usuario no existe.",
        request_id=request_id,
    )
