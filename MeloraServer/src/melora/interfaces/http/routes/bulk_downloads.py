"""`/api/v1/me/bulk-downloads` (M14 S6, `docs/specifications/m14-download-all.md` §4 y §15).

Traduce HTTP sobre `BulkDownloadService` (escrituras) y `BulkReader` (lecturas);
esta capa no abre transacciones. Dos decisiones propias:

1. **Álbum externo.** La foto del proveedor se pide aquí, antes de llamar al
   servicio y fuera de toda transacción (§3.1 paso 4). Se queda con las pistas
   de `ALLOWED_VIDEO_TYPES` en el orden del álbum. Proveedor caído es `503 provider_unavailable`, álbum sin
   datos `404`; el cupo de búsqueda agotado es `429`.
2. **Permisos.** `POST` y `preview` exigen `downloads.request`, `cancel` `downloads.manage.own`; los
   `GET` solo sesión, para que quien perdió el permiso siga viendo sus lotes.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Path, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from melora.acquisition.bulk_service import (
    EXTERNAL_ALBUM_REF_PREFIX,
    BulkCounts,
    BulkDeferralNotAcknowledgedError,
    BulkDownloadService,
    BulkListNotFoundError,
    BulkNotFoundError,
    CreateBulkOutcome,
    ExternalBulkTrack,
    UnsupportedBulkSourceError,
)
from melora.acquisition.models import BulkSourceKind
from melora.identity.permissions import Permission
from melora.identity.session_validation import AuthenticatedSession
from melora.interfaces.http.artwork_serving import ArtworkServing
from melora.interfaces.http.authentication import require_session
from melora.interfaces.http.bulk_reader import BulkReader
from melora.interfaces.http.capability import requires_permission, requires_session_only
from melora.interfaces.http.external_search import ExternalSearchService, ExternalStatus
from melora.interfaces.http.problem_json import problem_response
from melora.interfaces.http.rate_limit import RETRY_AFTER_HEADER
from melora.interfaces.http.refresh_session_rate_limit import RefreshSessionRateLimiter
from melora.interfaces.http.routes.search_result_click import _provider_unavailable_response
from melora.platform.errors import DatabaseUnavailableError
from melora.providers.catalog import ALLOWED_VIDEO_TYPES, CandidateTrack, is_album_browse_id

logger = logging.getLogger(__name__)

_DATABASE_UNAVAILABLE_RETRY_AFTER_SECONDS = 5
#: El cupo de búsqueda externa no dice cuándo se libera; la ventana es de un minuto.
_EXTERNAL_RATE_LIMITED_RETRY_AFTER_SECONDS = 60

#: Las fuentes que el contrato admite en el cuerpo (el resto de `BulkSourceKind`
#: no se crea por HTTP en M14).
_SourceKindName = Literal["playlist", "album", "liked", "external_album", "mix"]


class BulkSourceBody(BaseModel):
    model_config = {"extra": "forbid"}

    kind: _SourceKindName
    id: str = Field(min_length=1, max_length=256)


class BulkRequestBody(BaseModel):
    """`item_order` solo admite `null` (el orden lo da el servidor, arrastrar es
    M15) y `scope` solo `"missing"`: cualquier otro valor es `422`.
    """

    model_config = {"extra": "forbid"}

    source: BulkSourceBody
    scope: Literal["missing"] = "missing"
    item_order: None = None
    acknowledge_deferral: bool = False


def _request_id(request: Request) -> str | None:
    return getattr(request.state, "request_id", None)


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


def _rate_limited_response(request_id: str | None, retry_after_s: int) -> JSONResponse:
    response = problem_response(
        status_code=429,
        title="Demasiadas peticiones",
        code="rate_limited",
        detail=(
            "Se ha superado el límite de descargas masivas por minuto. "
            "Inténtalo de nuevo en un momento."
        ),
        request_id=request_id,
        retry_after_s=retry_after_s,
    )
    response.headers[RETRY_AFTER_HEADER] = str(retry_after_s)
    return response


def _not_found_response(request_id: str | None, detail: str) -> JSONResponse:
    return problem_response(
        status_code=404,
        title="No encontrado",
        code="not_found",
        detail=detail,
        request_id=request_id,
    )


def _list_not_found_response(kind: BulkSourceKind, request_id: str | None) -> JSONResponse:
    """Un mix ajeno o inexistente da el mismo `404` que `GET /me/mixes/{id}`."""
    if kind is BulkSourceKind.MIX:
        return problem_response(
            status_code=404,
            title="No encontrado",
            code="mix.not_found",
            detail="El mix no existe.",
            request_id=request_id,
        )
    return _not_found_response(request_id, "No hay ninguna lista tuya con ese identificador.")


def _unsupported_source_response(request_id: str | None) -> JSONResponse:
    return problem_response(
        status_code=422,
        title="Fuente no admitida",
        code="validation_error",
        detail="Ese tipo de lista no admite descarga masiva.",
        request_id=request_id,
    )


def _deferral_not_acknowledged_response(
    exc: BulkDeferralNotAcknowledgedError, request_id: str | None
) -> JSONResponse:
    """`fits_today` y `later` van en la raíz del cuerpo (m14 §15)."""
    return problem_response(
        status_code=409,
        title="Descarga diferida sin confirmar",
        code="bulk.deferral_not_acknowledged",
        detail="Parte de las pistas quedaría para más tarde; confirma para continuar.",
        request_id=request_id,
        extra={"fits_today": exc.fits_today, "later": exc.later},
    )


def _nothing_missing_summary(counts: BulkCounts) -> dict[str, int]:
    return {
        "total": counts.total,
        "available": counts.available,
        "downloading": 0,
        "queued": 0,
        "needs_pick": 0,
        "failed": 0,
        "cancelled": 0,
    }


@dataclass(frozen=True, slots=True)
class _SourceArguments:
    kind: BulkSourceKind
    source_ref: str
    #: Foto del proveedor (`external_album` sin copia).
    external_tracks: list[ExternalBulkTrack] | None
    #: Pistas de la copia del catálogo, en orden de álbum (`external_album` con copia).
    copy_track_ids: list[uuid.UUID] | None


def _external_track(candidate: CandidateTrack, artwork_id: uuid.UUID | None) -> ExternalBulkTrack:
    """`thumbnail` es `null`: el proveedor no da carátula por pista del álbum.

    `artwork_id` es la carátula del álbum, registrada por el servidor a partir de las
    imágenes que leyó del proveedor (M27 S9c); nunca viene del cliente.
    """
    return ExternalBulkTrack(
        video_id=candidate.video_id,
        display_snapshot={
            "title": candidate.title,
            "artists": [artist.name for artist in candidate.artists],
            "duration": None if candidate.duration_s is None else candidate.duration_s * 1000,
            "thumbnail": None,
            "artwork_id": None if artwork_id is None else str(artwork_id),
        },
    )


async def _external_snapshot(
    external_search: ExternalSearchService,
    artwork: ArtworkServing | None,
    *,
    user_id: uuid.UUID,
    browse_id: str,
    request_id: str | None,
) -> list[ExternalBulkTrack] | JSONResponse:
    fetched = await external_search.fetch_album(user_id=user_id, browse_id=browse_id)
    if fetched.status is ExternalStatus.RATE_LIMITED:
        return _rate_limited_response(request_id, _EXTERNAL_RATE_LIMITED_RETRY_AFTER_SECONDS)
    if fetched.status in (ExternalStatus.UNAVAILABLE, ExternalStatus.NOT_FOUND):
        return _provider_unavailable_response(request_id)
    if fetched.album is None:
        return _not_found_response(request_id, "No hay ningún álbum externo con ese identificador.")
    # Una sola carátula para todo el álbum, registrada fuera de la transacción de `create_bulk`.
    artwork_id = (
        None
        if artwork is None
        else await artwork.register_source(fetched.album.images, "cover")
    )
    return [
        _external_track(candidate, artwork_id)
        for candidate in fetched.album.tracks
        if candidate.video_type in ALLOWED_VIDEO_TYPES
    ]


def build_bulk_downloads_router(
    service: BulkDownloadService,
    reader: BulkReader,
    external_search: ExternalSearchService,
    create_rate_limiter: RefreshSessionRateLimiter,
    cancel_rate_limiter: RefreshSessionRateLimiter,
    artwork: ArtworkServing | None = None,
) -> APIRouter:
    """`create_rate_limiter` lo comparten `POST` y `preview` (10/min); el de
    `cancel` es propio (30/min). Los límites los fija `app.py`.
    """
    router = APIRouter()

    async def source_arguments(
        body: BulkRequestBody, *, user_id: uuid.UUID, request_id: str | None
    ) -> _SourceArguments | JSONResponse:
        """`kind`, `source_ref` y, para `external_album`, la foto: la copia del
        catálogo si la hay (S4c, sin llamar al proveedor) o la del proveedor.
        """
        kind = BulkSourceKind(body.source.kind)
        if kind is not BulkSourceKind.EXTERNAL_ALBUM:
            return _SourceArguments(kind, body.source.id, None, None)
        browse_id = body.source.id
        if not is_album_browse_id(browse_id):
            return problem_response(
                status_code=422,
                title="Identificador no válido",
                code="validation_error",
                detail="El identificador del álbum no tiene un formato válido.",
                request_id=request_id,
            )
        try:
            copy_track_ids = await service.album_copy_track_ids(browse_id)
        except DatabaseUnavailableError:
            logger.error(
                "bulk_downloads: base de datos no disponible leyendo la copia (request_id=%s)",
                request_id,
            )
            return _database_unavailable_response(request_id)
        if copy_track_ids is not None:
            return _SourceArguments(kind, EXTERNAL_ALBUM_REF_PREFIX + browse_id, None, copy_track_ids)
        tracks = await _external_snapshot(
            external_search, artwork, user_id=user_id, browse_id=browse_id, request_id=request_id
        )
        if isinstance(tracks, JSONResponse):
            return tracks
        return _SourceArguments(kind, EXTERNAL_ALBUM_REF_PREFIX + browse_id, tracks, None)

    @router.post(
        "/api/v1/me/bulk-downloads",
        include_in_schema=False,
        **requires_permission(Permission.DOWNLOADS_REQUEST),
    )
    async def create_bulk_download(
        request: Request,
        body: BulkRequestBody,
        session: AuthenticatedSession = Depends(require_session),
    ) -> JSONResponse:
        request_id = _request_id(request)
        allowed, retry_after_s = create_rate_limiter.hit(str(session.user_id))
        if not allowed:
            return _rate_limited_response(request_id, retry_after_s)

        arguments = await source_arguments(body, user_id=session.user_id, request_id=request_id)
        if isinstance(arguments, JSONResponse):
            return arguments

        try:
            result = await service.create_bulk(
                user_id=session.user_id,
                session_id=session.session_id,
                source_kind=arguments.kind,
                source_ref=arguments.source_ref,
                external_tracks=arguments.external_tracks,
                copy_track_ids=arguments.copy_track_ids,
                acknowledge_deferral=body.acknowledge_deferral,
            )
            if result.outcome is CreateBulkOutcome.NOTHING_MISSING:
                return JSONResponse(
                    status_code=200,
                    content={
                        "result": "nothing_missing",
                        "version": await reader.read_version(user_id=session.user_id),
                        "download_summary": _nothing_missing_summary(result.counts),
                    },
                )
            assert result.bulk is not None
            versioned_bulk = await reader.body_of(result.bulk)
        except DatabaseUnavailableError:
            logger.error(
                "bulk_downloads.create: base de datos no disponible (request_id=%s)", request_id
            )
            return _database_unavailable_response(request_id)
        except BulkDeferralNotAcknowledgedError as exc:
            return _deferral_not_acknowledged_response(exc, request_id)
        except BulkListNotFoundError:
            return _list_not_found_response(arguments.kind, request_id)
        except UnsupportedBulkSourceError:
            return _unsupported_source_response(request_id)

        is_created = result.outcome is CreateBulkOutcome.CREATED
        return JSONResponse(
            status_code=201 if is_created else 200,
            content={
                "result": "created" if is_created else "joined",
                "version": versioned_bulk.version,
                "bulk": versioned_bulk.body,
            },
        )

    @router.post(
        "/api/v1/me/bulk-downloads/preview",
        include_in_schema=False,
        **requires_permission(Permission.DOWNLOADS_REQUEST),
    )
    async def preview_bulk_download(
        request: Request,
        body: BulkRequestBody,
        session: AuthenticatedSession = Depends(require_session),
    ) -> JSONResponse:
        request_id = _request_id(request)
        allowed, retry_after_s = create_rate_limiter.hit(str(session.user_id))
        if not allowed:
            return _rate_limited_response(request_id, retry_after_s)

        arguments = await source_arguments(body, user_id=session.user_id, request_id=request_id)
        if isinstance(arguments, JSONResponse):
            return arguments

        try:
            preview = await service.preview_bulk(
                user_id=session.user_id,
                source_kind=arguments.kind,
                source_ref=arguments.source_ref,
                external_tracks=arguments.external_tracks,
                copy_track_ids=arguments.copy_track_ids,
            )
        except DatabaseUnavailableError:
            logger.error(
                "bulk_downloads.preview: base de datos no disponible (request_id=%s)", request_id
            )
            return _database_unavailable_response(request_id)
        except BulkListNotFoundError:
            return _list_not_found_response(arguments.kind, request_id)
        except UnsupportedBulkSourceError:
            return _unsupported_source_response(request_id)

        return JSONResponse(
            status_code=200,
            content={
                "would_join": preview.would_join,
                "total": preview.total,
                "missing": preview.missing,
                "external_missing": preview.external_missing,
                "fits_today": preview.fits_today,
                "later": preview.later,
            },
        )

    @router.get(
        "/api/v1/me/bulk-downloads",
        include_in_schema=False,
        **requires_session_only(),
    )
    async def list_bulk_downloads(
        request: Request,
        session: AuthenticatedSession = Depends(require_session),
    ) -> JSONResponse:
        request_id = _request_id(request)
        try:
            listing = await reader.list_bodies(user_id=session.user_id)
        except DatabaseUnavailableError:
            logger.error(
                "bulk_downloads.list: base de datos no disponible (request_id=%s)", request_id
            )
            return _database_unavailable_response(request_id)
        return JSONResponse(
            status_code=200, content={"version": listing.version, "items": listing.bodies}
        )

    @router.get(
        "/api/v1/me/bulk-downloads/{bulk_id}",
        include_in_schema=False,
        **requires_session_only(),
    )
    async def read_bulk_download(
        request: Request,
        bulk_id: Annotated[uuid.UUID, Path()],
        session: AuthenticatedSession = Depends(require_session),
    ) -> JSONResponse:
        request_id = _request_id(request)
        try:
            read = await reader.read_body(user_id=session.user_id, bulk_id=bulk_id)
        except DatabaseUnavailableError:
            logger.error(
                "bulk_downloads.read: base de datos no disponible (request_id=%s)", request_id
            )
            return _database_unavailable_response(request_id)
        if read is None:
            return _not_found_response(
                request_id, "No hay ninguna descarga masiva tuya con ese identificador."
            )
        return JSONResponse(status_code=200, content={"version": read.version, "bulk": read.body})

    @router.post(
        "/api/v1/me/bulk-downloads/{bulk_id}/cancel",
        include_in_schema=False,
        # Como la cancelación suelta (`downloads.py`): quien perdió
        # `downloads.request` debe poder parar su propio lote.
        **requires_permission(Permission.DOWNLOADS_MANAGE_OWN),
    )
    async def cancel_bulk_download(
        request: Request,
        bulk_id: Annotated[uuid.UUID, Path()],
        session: AuthenticatedSession = Depends(require_session),
    ) -> JSONResponse:
        request_id = _request_id(request)
        allowed, retry_after_s = cancel_rate_limiter.hit(str(session.user_id))
        if not allowed:
            return _rate_limited_response(request_id, retry_after_s)
        try:
            cancelled = await service.cancel_bulk(user_id=session.user_id, bulk_id=bulk_id)
            versioned_bulk = await reader.body_of(cancelled)
        except DatabaseUnavailableError:
            logger.error(
                "bulk_downloads.cancel: base de datos no disponible (request_id=%s)", request_id
            )
            return _database_unavailable_response(request_id)
        except BulkNotFoundError:
            return _not_found_response(
                request_id, "No hay ninguna descarga masiva tuya con ese identificador."
            )
        return JSONResponse(
            status_code=200,
            content={"version": versioned_bulk.version, "bulk": versioned_bulk.body},
        )

    return router
