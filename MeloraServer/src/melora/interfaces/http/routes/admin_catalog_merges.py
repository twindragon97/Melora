"""Registro de merges y deshacer un merge (M24d S8 y S7b, spec m24d-merge §2.4 y §2.7).

`GET /api/v1/admin/catalog/merges` y `POST /api/v1/admin/catalog/merges/{merge_id}/undo`. Exigen `catalog.correct`;
van `no-store` por el prefijo `/api/v1/admin/catalog/`. El registro sirve `kind=track` y `kind=artist` con el mismo
flujo; el resumen de artista son `{id, name, artwork}` (§2.1).
"""

from __future__ import annotations

import logging
import uuid
from typing import Literal

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import JSONResponse

from melora.catalog.duplicate_candidates import MAX_PAGE_SIZE, ArtistSummary, TrackSummary
from melora.catalog.merge_registry import InvalidMergeCursorError, MergeRegistryReader
from melora.catalog.merge_undo import MergeNotFoundError, MergeUndo, MergeUndoBlockedError
from melora.catalog.track_merge import (
    MergeAuditMissingError,
    MergeBusyError,
    MergeConflictError,
    MergeInvalidRequestError,
    MergeStaleError,
    TrackMergeDeniedError,
    sqlstate_of,
)
from melora.identity.permissions import Permission
from melora.identity.session_validation import AuthenticatedSession
from melora.interfaces.http.artwork_serving import ArtworkServing, touch_task_of
from melora.interfaces.http.authentication import require_session
from melora.interfaces.http.authorization import PermissionDeniedError
from melora.interfaces.http.capability import requires_permission
from melora.interfaces.http.problem_json import problem_response
from melora.interfaces.http.routes.admin_downloads_queue import _database_unavailable_response
from melora.platform.errors import DatabaseUnavailableError

logger = logging.getLogger(__name__)

_DEFAULT_PAGE_SIZE = 25
_MERGES_PATH = "/api/v1/admin/catalog/merges"


def _conflict(code: str, detail: str, request_id: str | None, extra: dict[str, object] | None = None) -> JSONResponse:
    return problem_response(
        status_code=409, title="Conflicto", code=code, detail=detail, request_id=request_id, extra=extra
    )


def build_admin_catalog_merges_router(
    reader: MergeRegistryReader, undoer: MergeUndo, artwork: ArtworkServing | None = None
) -> APIRouter:
    router = APIRouter()

    @router.get(_MERGES_PATH, include_in_schema=False, **requires_permission(Permission.CATALOG_CORRECT))
    async def list_merges(
        request: Request,
        kind: Literal["track", "artist"] = Query(...),
        cursor: str | None = Query(default=None),
        limit: int = Query(default=_DEFAULT_PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE),
        session: AuthenticatedSession = Depends(require_session),
    ) -> JSONResponse:
        request_id = getattr(request.state, "request_id", None)
        try:
            page = await reader.list_merges(kind=kind, limit=limit, cursor=cursor)
            entity_ids = list(
                dict.fromkeys(
                    entity.id for record in page.records for entity in (record.absorbed, record.survivor)
                )
            )
            id_filter = {"track_ids": entity_ids} if kind == "track" else {"artist_ids": entity_ids}
            request_artwork = (
                await artwork.load(session, wait_for_thumbnails=False, **id_filter)
                if artwork is not None and entity_ids
                else None
            )
        except InvalidMergeCursorError:
            return problem_response(
                status_code=422,
                title="Datos inválidos",
                code="validation_error",
                detail="El cursor no es válido.",
                request_id=request_id,
                extra={"errors": [{"field": "cursor", "code": "invalid"}]},
            )
        except DatabaseUnavailableError:
            logger.error("admin.catalog.merges: base de datos no disponible (request_id=%s)", request_id)
            return _database_unavailable_response(request_id)

        def artist_summary(artist: ArtistSummary) -> dict[str, object]:
            return {
                "id": str(artist.id),
                "name": artist.name,
                "artwork": None if request_artwork is None else request_artwork.artist_artwork(artist.id),
            }

        def track_summary(track: TrackSummary) -> dict[str, object]:
            return {
                "id": str(track.id),
                "title": track.title,
                "artist_name": track.artist_name,
                "duration_ms": track.duration_ms,
                "version_type": track.version_type,
                "artwork": None if request_artwork is None else request_artwork.track_artwork(track.id),
                "has_audio": track.has_audio,
                "is_downloading": track.is_downloading,
            }

        summary = track_summary if kind == "track" else artist_summary
        body = {
            "items": [
                {
                    "merge_id": str(record.merge_id),
                    "kind": record.kind,
                    "absorbed": summary(record.absorbed),
                    "survivor": summary(record.survivor),
                    "actor_display_name": record.actor_display_name,
                    "merged_at": record.merged_at.isoformat(),
                    "reason": record.reason,
                    "undone_at": None if record.undone_at is None else record.undone_at.isoformat(),
                    "can_undo": record.can_undo,
                    "undo_blocked_by": record.undo_blocked_by,
                }
                for record in page.records
            ],
            "next_cursor": page.next_cursor,
        }
        return JSONResponse(content=body, background=touch_task_of(artwork, request_artwork))

    @router.post(_MERGES_PATH + "/{merge_id}/undo", include_in_schema=False, **requires_permission(Permission.CATALOG_CORRECT))
    async def undo_merge(
        request: Request, merge_id: uuid.UUID, session: AuthenticatedSession = Depends(require_session)
    ) -> JSONResponse:
        request_id = getattr(request.state, "request_id", None)
        try:
            result = await undoer.undo(
                actor_user_id=session.user_id, actor_session_id=session.session_id, merge_id=merge_id
            )
        except MergeNotFoundError:
            return problem_response(
                status_code=404,
                title="No encontrado",
                code="not_found",
                detail="El merge no existe.",
                request_id=request_id,
            )
        except MergeUndoBlockedError as exc:
            return _conflict(
                "merge.undo_blocked",
                "Este merge ya no se puede deshacer.",
                request_id,
                extra={
                    "reason": exc.reason,
                    "blocking_merge_id": None if exc.blocking_merge_id is None else str(exc.blocking_merge_id),
                },
            )
        except MergeStaleError:
            return _conflict("merge.stale", "Alguna de las pistas ya no está como el merge la dejó.", request_id)
        except MergeBusyError as busy:
            logger.warning("admin.catalog.merges: pistas ocupadas (request_id=%s, sqlstate=%s)", request_id, busy.sqlstate)
            return _conflict("merge.busy", "Las pistas están ocupadas. Inténtalo de nuevo.", request_id)
        except MergeInvalidRequestError:
            return problem_response(
                status_code=400,
                title="Petición inválida",
                code="merge.invalid_request",
                detail="Los argumentos del undo no son válidos.",
                request_id=request_id,
            )
        except MergeConflictError:
            return _conflict("merge.conflict", "Couldn't undo. Nothing was changed.", request_id)
        except TrackMergeDeniedError as exc:
            raise PermissionDeniedError(Permission.CATALOG_CORRECT) from exc
        except MergeAuditMissingError:
            # Defecto de Melora, no del usuario: la ruta no escribio la auditoria que la funcion exige.
            logger.error("admin.catalog.undo: falta la auditoria del undo sqlstate=P0M20 (request_id=%s)", request_id)
            return problem_response(
                status_code=500,
                title="Error interno",
                code="internal_error",
                detail="Ha ocurrido un error inesperado. Consulta los registros del servidor con el request_id indicado.",
                request_id=request_id,
            )
        except DatabaseUnavailableError as exc:
            cause = exc.__cause__
            logger.error(
                "admin.catalog.undo: no se pudo deshacer (request_id=%s, cause=%s, sqlstate=%s)",
                request_id,
                type(cause).__name__,
                None if cause is None else sqlstate_of(cause),
            )
            return _database_unavailable_response(request_id)
        return JSONResponse(content={"merge_id": str(result.merge_id), "undone_at": result.undone_at.isoformat()})

    return router
