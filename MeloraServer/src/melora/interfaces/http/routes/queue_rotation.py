"""Rotación de la cola (M15 S6b2; ADR-0028 §6, `docs/specifications/m15-queue.md` §1.7).

Dos rutas sobre `QueueRotationService`:

- `POST /api/v1/me/bulk-downloads/{bulk_id}/rotate` con `{"track_id": uuid}` o
  `{"external_video_id": str}` (exactamente uno, D-243);
- `POST /api/v1/me/downloads/{job_id}/rotate` sin cuerpo.

Las dos responden `200 {"revision", "version"}` y exigen `downloads.manage.own`
(como cancelar: quien perdió `downloads.request` debe poder reordenar lo suyo).
El limitador es **uno** para las cuatro acciones de cola de M15 (estas dos y
`pause`/`resume` de S7a), por usuario; lo construye `app.py` y se pasa aquí.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable
from typing import Annotated

from fastapi import APIRouter, Depends, Path, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, model_validator

from melora.acquisition.bulk_service import BulkNotFoundError
from melora.acquisition.queue_rotation import (
    DownloadRequestNotFoundError,
    NotInBulkError,
    NotQueuedError,
    QueueRotationService,
    RotationResult,
)
from melora.identity.permissions import Permission
from melora.identity.session_validation import AuthenticatedSession
from melora.interfaces.http.authentication import require_session
from melora.interfaces.http.capability import requires_permission
from melora.interfaces.http.problem_json import problem_response
from melora.interfaces.http.rate_limit import RETRY_AFTER_HEADER
from melora.interfaces.http.refresh_session_rate_limit import RefreshSessionRateLimiter
from melora.platform.errors import DatabaseUnavailableError

logger = logging.getLogger(__name__)

_DATABASE_UNAVAILABLE_RETRY_AFTER_SECONDS = 5


class RotateBulkItemBody(BaseModel):
    model_config = {"extra": "forbid"}

    track_id: uuid.UUID | None = None
    #: Para una externa en «Matching…» que aún no tiene pista (D-243).
    external_video_id: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_-]{1,64}$")

    @model_validator(mode="after")
    def _exactly_one_reference(self) -> RotateBulkItemBody:
        if (self.track_id is None) == (self.external_video_id is None):
            raise ValueError("Se exige exactamente uno de track_id o external_video_id.")
        return self


def _request_id(request: Request) -> str | None:
    return getattr(request.state, "request_id", None)


def _rate_limited_response(request_id: str | None, retry_after_s: int) -> JSONResponse:
    response = problem_response(
        status_code=429,
        title="Demasiadas peticiones",
        code="rate_limited",
        detail="Se ha superado el límite de acciones sobre la cola por minuto. "
        "Inténtalo de nuevo en un momento.",
        request_id=request_id,
        retry_after_s=retry_after_s,
    )
    response.headers[RETRY_AFTER_HEADER] = str(retry_after_s)
    return response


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


def _not_found_response(request_id: str | None, detail: str) -> JSONResponse:
    return problem_response(
        status_code=404, title="No encontrado", code="not_found", detail=detail, request_id=request_id
    )


def _conflict_response(request_id: str | None, code: str, detail: str) -> JSONResponse:
    return problem_response(
        status_code=409, title="Conflicto", code=code, detail=detail, request_id=request_id
    )


def _result_response(result: RotationResult) -> JSONResponse:
    return JSONResponse(
        status_code=200, content={"revision": result.revision, "version": result.version}
    )


def build_queue_rotation_router(
    service: QueueRotationService,
    rate_limiter: RefreshSessionRateLimiter,
    on_rotated: Callable[[], None] | None = None,
) -> APIRouter:
    """`on_rotated` se llama solo si la rotación escribió (`wrote`): despierta al
    drenador para que identifique ya lo que acaba de subir (D-243).
    """
    router = APIRouter()

    def respond(result: RotationResult) -> JSONResponse:
        if result.wrote and on_rotated is not None:
            on_rotated()
        return _result_response(result)

    @router.post(
        "/api/v1/me/bulk-downloads/{bulk_id}/rotate",
        include_in_schema=False,
        **requires_permission(Permission.DOWNLOADS_MANAGE_OWN),
    )
    async def rotate_bulk_item(
        request: Request,
        bulk_id: Annotated[uuid.UUID, Path()],
        body: RotateBulkItemBody,
        session: AuthenticatedSession = Depends(require_session),
    ) -> JSONResponse:
        request_id = _request_id(request)
        allowed, retry_after_s = rate_limiter.hit(str(session.user_id))
        if not allowed:
            return _rate_limited_response(request_id, retry_after_s)
        try:
            result = await service.rotate_bulk_item(
                user_id=session.user_id,
                bulk_id=bulk_id,
                track_id=body.track_id,
                external_video_id=body.external_video_id,
            )
        except DatabaseUnavailableError:
            logger.error(
                "queue_rotation.bulk: base de datos no disponible (request_id=%s)", request_id
            )
            return _database_unavailable_response(request_id)
        except BulkNotFoundError:
            return _not_found_response(
                request_id, "No hay ninguna descarga masiva tuya con ese identificador."
            )
        except NotInBulkError:
            return _conflict_response(
                request_id, "conflict.not_in_bulk", "Esa pista no está en el lote."
            )
        except NotQueuedError:
            return _conflict_response(
                request_id, "conflict.not_queued", "Esa pista no está en la cola."
            )
        return respond(result)

    @router.post(
        "/api/v1/me/downloads/{job_id}/rotate",
        include_in_schema=False,
        **requires_permission(Permission.DOWNLOADS_MANAGE_OWN),
    )
    async def rotate_download_row(
        request: Request,
        job_id: Annotated[uuid.UUID, Path()],
        session: AuthenticatedSession = Depends(require_session),
    ) -> JSONResponse:
        request_id = _request_id(request)
        allowed, retry_after_s = rate_limiter.hit(str(session.user_id))
        if not allowed:
            return _rate_limited_response(request_id, retry_after_s)
        try:
            result = await service.rotate_download_row(user_id=session.user_id, job_id=job_id)
        except DatabaseUnavailableError:
            logger.error(
                "queue_rotation.row: base de datos no disponible (request_id=%s)", request_id
            )
            return _database_unavailable_response(request_id)
        except DownloadRequestNotFoundError:
            return _not_found_response(
                request_id, "No hay ninguna descarga tuya con ese identificador."
            )
        except NotInBulkError:
            return _conflict_response(
                request_id, "conflict.not_in_bulk", "Esa descarga no pertenece a ningún lote."
            )
        except NotQueuedError:
            return _conflict_response(
                request_id, "conflict.not_queued", "Esa descarga no está en la cola."
            )
        return respond(result)

    return router
