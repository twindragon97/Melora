"""Candidatos a duplicado y su descarte (M24d S6a/S6b, spec m24d-merge §2.1 y §2.5).

`GET /api/v1/admin/catalog/duplicates`, `POST .../duplicates/dismiss` y `.../undismiss`. Exigen
`catalog.correct`; van `no-store` por el prefijo `/api/v1/admin/catalog/`.

`GET /api/v1/admin/catalog/{kind}/{id}/merge-preview?into={id}` (S6c, §2.2) es la vista previa de la pantalla de
comparar; comparte permiso y la respuesta de `kind=artist`.

`kind=artist` ya lista candidatos (M24d-2 S12-1), fusiona (S12-3b) y descarta (S12-5). La vista previa sigue
respondiendo `404 catalog.duplicates_kind_unavailable` hasta su pieza: una lista vacía se pintaría como
«no hay duplicados», que sería falso.
"""

from __future__ import annotations

import logging
import uuid
from typing import Literal, NamedTuple

from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from melora.catalog.artist_merge import ArtistMerge, MergeArtistNotFoundError, MergeSameArtistError
from melora.catalog.duplicate_candidates import (
    MAX_PAGE_SIZE,
    DuplicateCandidatesReader,
    ArtistSummary,
    InvalidCursorError,
    TrackSummary,
)
from melora.catalog.duplicate_dismissal import (
    DuplicateDismissal,
    DuplicateDismissalDeniedError,
    SameTrackError,
    TrackNotFoundError,
)
from melora.catalog.merge_preview import ArtistDetail, MergePreviewReader, TrackDetail
from melora.catalog.track_merge import (
    MergeAuditMissingError,
    MergeBusyError,
    MergeConflictError,
    MergeInvalidRequestError,
    MergeMbidConflictError,
    MergeStaleError,
    MergeTrackNotFoundError,
    TrackMerge,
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
_SIGNAL_KIND = "same_title_artist"
_DUPLICATES_PATH = "/api/v1/admin/catalog/duplicates"


class _DismissBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["track", "artist"]
    a_id: uuid.UUID
    b_id: uuid.UUID


_MAX_REASON_LENGTH = 500


class _MergeBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    into_id: uuid.UUID
    reason: str | None = Field(default=None, max_length=_MAX_REASON_LENGTH)


def _merge_problem(status_code: int, title: str, code: str, detail: str, request_id: str | None) -> JSONResponse:
    return problem_response(status_code=status_code, title=title, code=code, detail=detail, request_id=request_id)


class _MergeNoun(NamedTuple):
    """Las palabras de los errores de merge, que cambian con el `kind` (género y número incluidos)."""

    plural: str
    same_entity_detail: str
    dismiss_missing_detail: str
    busy_detail: str
    preview_missing_detail: str


_MERGE_NOUNS = {
    "track": _MergeNoun(
        "pistas",
        "Las dos pistas son la misma.",
        "Alguna de las pistas no existe.",
        "Las pistas están ocupadas. Inténtalo de nuevo.",
        "Alguna de las pistas no existe o ya está fusionada.",
    ),
    "artist": _MergeNoun(
        "artistas",
        "Los dos artistas son el mismo.",
        "Alguno de los artistas no existe.",
        "Los artistas están ocupados. Inténtalo de nuevo.",
        "Alguno de los artistas no existe o ya está fusionado.",
    ),
}


def _same_entity_problem(noun: _MergeNoun, request_id: str | None) -> JSONResponse:
    return problem_response(
        status_code=422,
        title="Datos inválidos",
        code="validation_error",
        detail=noun.same_entity_detail,
        request_id=request_id,
        extra={"errors": [{"field": "into_id", "code": "same_as_id"}]},
    )


def _kind_unavailable(request_id: str | None) -> JSONResponse:
    return problem_response(
        status_code=404,
        title="No encontrado",
        code="catalog.duplicates_kind_unavailable",
        detail="Los duplicados de artistas aún no están disponibles.",
        request_id=request_id,
    )


def build_admin_catalog_duplicates_router(
    reader: DuplicateCandidatesReader,
    dismissal: DuplicateDismissal,
    previews: MergePreviewReader,
    merger: TrackMerge,
    artist_merger: ArtistMerge,
    artwork: ArtworkServing | None = None,
) -> APIRouter:
    router = APIRouter()

    async def _list_artist_duplicates(
        request: Request, session: AuthenticatedSession, cursor: str | None, limit: int, dismissed: bool
    ) -> JSONResponse:
        request_id = getattr(request.state, "request_id", None)
        try:
            page = await reader.list_artists(limit=limit, cursor=cursor, dismissed=dismissed)
            artist_ids = list(
                dict.fromkeys(
                    artist_id for pair in page.pairs for artist_id in (pair.low.id, pair.high.id)
                )
            )
            request_artwork = (
                await artwork.load(session, artist_ids=artist_ids, wait_for_thumbnails=False)
                if artwork is not None and artist_ids
                else None
            )
        except InvalidCursorError:
            return problem_response(
                status_code=422,
                title="Datos inválidos",
                code="validation_error",
                detail="El cursor no es válido.",
                request_id=request_id,
                extra={"errors": [{"field": "cursor", "code": "invalid"}]},
            )
        except DatabaseUnavailableError:
            logger.error("admin.catalog.duplicates: base de datos no disponible (request_id=%s)", request_id)
            return _database_unavailable_response(request_id)

        def summary(artist: ArtistSummary) -> dict[str, object]:
            return {
                "id": str(artist.id),
                "name": artist.name,
                "artwork": None if request_artwork is None else request_artwork.artist_artwork(artist.id),
            }

        body = {
            "items": [
                {
                    "pair_key": pair.pair_key,
                    "a": summary(pair.low),
                    "b": summary(pair.high),
                    "signals": [{"kind": kind} for kind in pair.signal_kinds],
                }
                for pair in page.pairs
            ],
            "next_cursor": page.next_cursor,
            "total": page.total,
        }
        return JSONResponse(content=body, background=touch_task_of(artwork, request_artwork))

    async def _artist_merge_preview(
        request: Request, session: AuthenticatedSession, absorbed_id: uuid.UUID, survivor_id: uuid.UUID
    ) -> JSONResponse:
        request_id = getattr(request.state, "request_id", None)
        try:
            found = await previews.preview_artists(absorbed_id=absorbed_id, survivor_id=survivor_id)
            if found is None:
                return problem_response(
                    status_code=404,
                    title="No encontrado",
                    code="not_found",
                    detail=_MERGE_NOUNS["artist"].preview_missing_detail,
                    request_id=request_id,
                )
            request_artwork = (
                await artwork.load(
                    session, artist_ids=[found.absorbed.id, found.survivor.id], wait_for_thumbnails=False
                )
                if artwork is not None
                else None
            )
        except DatabaseUnavailableError:
            logger.error("admin.catalog.merge_preview: base de datos no disponible (request_id=%s)", request_id)
            return _database_unavailable_response(request_id)

        def detail(artist: ArtistDetail) -> dict[str, object]:
            return {
                "id": str(artist.id),
                "name": artist.name,
                "artwork": None if request_artwork is None else request_artwork.artist_artwork(artist.id),
                "youtube_channel_id": artist.youtube_channel_id,
                "mbid": artist.mbid,
                "track_count": artist.track_count,
                "album_count": artist.album_count,
                "created_at": artist.created_at.isoformat(),
            }

        body = {
            "absorbed": detail(found.absorbed),
            "survivor": detail(found.survivor),
            "audio_outcome": "none",
            "cancels_download": False,
            "warnings": [],
            "blocked": found.blocked,
            "suggested_survivor_id": str(found.suggested_survivor_id),
        }
        return JSONResponse(content=body, background=touch_task_of(artwork, request_artwork))

    @router.get(_DUPLICATES_PATH, include_in_schema=False, **requires_permission(Permission.CATALOG_CORRECT))
    async def list_duplicates(
        request: Request,
        kind: Literal["track", "artist"] = Query(...),
        cursor: str | None = Query(default=None),
        limit: int = Query(default=_DEFAULT_PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE),
        dismissed: bool = Query(default=False),
        session: AuthenticatedSession = Depends(require_session),
    ) -> JSONResponse:
        request_id = getattr(request.state, "request_id", None)
        if kind == "artist":
            return await _list_artist_duplicates(request, session, cursor, limit, dismissed)
        try:
            page = await reader.list_tracks(limit=limit, cursor=cursor, dismissed=dismissed)
            track_ids = list(
                dict.fromkeys(
                    track_id for pair in page.pairs for track_id in (pair.low.id, pair.high.id)
                )
            )
            request_artwork = (
                await artwork.load(session, track_ids=track_ids, wait_for_thumbnails=False)
                if artwork is not None and track_ids
                else None
            )
        except InvalidCursorError:
            return problem_response(
                status_code=422,
                title="Datos inválidos",
                code="validation_error",
                detail="El cursor no es válido.",
                request_id=request_id,
                extra={"errors": [{"field": "cursor", "code": "invalid"}]},
            )
        except DatabaseUnavailableError:
            logger.error("admin.catalog.duplicates: base de datos no disponible (request_id=%s)", request_id)
            return _database_unavailable_response(request_id)

        def summary(track: TrackSummary) -> dict[str, object]:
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

        body = {
            "items": [
                {
                    "pair_key": pair.pair_key,
                    "a": summary(pair.low),
                    "b": summary(pair.high),
                    "signals": [{"kind": _SIGNAL_KIND, "duration_delta_ms": pair.duration_delta_ms}],
                }
                for pair in page.pairs
            ],
            "next_cursor": page.next_cursor,
            "total": page.total,
        }
        return JSONResponse(content=body, background=touch_task_of(artwork, request_artwork))

    @router.get(
        "/api/v1/admin/catalog/{kind}/{track_id}/merge-preview",
        include_in_schema=False,
        **requires_permission(Permission.CATALOG_CORRECT),
    )
    async def merge_preview(
        request: Request,
        track_id: uuid.UUID,
        kind: Literal["track", "artist"],
        into: uuid.UUID = Query(...),
        session: AuthenticatedSession = Depends(require_session),
    ) -> JSONResponse:
        request_id = getattr(request.state, "request_id", None)
        noun = _MERGE_NOUNS[kind]
        if track_id == into:
            return problem_response(
                status_code=422,
                title="Datos inválidos",
                code="validation_error",
                detail=noun.same_entity_detail,
                request_id=request_id,
                extra={"errors": [{"field": "into", "code": "same_as_id"}]},
            )
        if kind == "artist":
            return await _artist_merge_preview(request, session, track_id, into)
        try:
            found = await previews.preview_tracks(absorbed_id=track_id, survivor_id=into)
            if found is None:
                return problem_response(
                    status_code=404,
                    title="No encontrado",
                    code="not_found",
                    detail=noun.preview_missing_detail,
                    request_id=request_id,
                )
            request_artwork = (
                await artwork.load(
                    session, track_ids=[found.absorbed.id, found.survivor.id], wait_for_thumbnails=False
                )
                if artwork is not None
                else None
            )
        except DatabaseUnavailableError:
            logger.error("admin.catalog.merge_preview: base de datos no disponible (request_id=%s)", request_id)
            return _database_unavailable_response(request_id)

        def detail(track: TrackDetail) -> dict[str, object]:
            return {
                "id": str(track.id),
                "title": track.title,
                "artist_name": track.artist_name,
                "featured": track.featured,
                "artwork": None if request_artwork is None else request_artwork.track_artwork(track.id),
                "duration_ms": track.duration_ms,
                "version_type": track.version_type,
                "version_label": track.version_label,
                "explicitness": track.explicitness,
                "albums": [{"id": str(album.id), "title": album.title} for album in track.albums],
                "video_id": track.video_id,
                "audio_state": track.audio_state,
                "created_at": track.created_at.isoformat(),
            }

        body = {
            "absorbed": detail(found.absorbed),
            "survivor": detail(found.survivor),
            "audio_outcome": found.audio_outcome,
            "cancels_download": found.cancels_download,
            "warnings": found.warnings,
            "blocked": None,
            "suggested_survivor_id": str(found.suggested_survivor_id),
        }
        return JSONResponse(content=body, background=touch_task_of(artwork, request_artwork))

    @router.post(
        "/api/v1/admin/catalog/{kind}/{track_id}/merge",
        include_in_schema=False,
        **requires_permission(Permission.CATALOG_CORRECT),
    )
    async def merge_tracks(
        request: Request,
        track_id: uuid.UUID,
        body: _MergeBody,
        kind: Literal["track", "artist"],
        session: AuthenticatedSession = Depends(require_session),
    ) -> JSONResponse:
        request_id = getattr(request.state, "request_id", None)
        service = merger if kind == "track" else artist_merger
        noun = _MERGE_NOUNS[kind]
        if track_id == body.into_id:
            return _same_entity_problem(noun, request_id)
        try:
            result = await service.merge(
                actor_user_id=session.user_id,
                actor_session_id=session.session_id,
                absorbed_id=track_id,
                survivor_id=body.into_id,
                reason=body.reason,
            )
        except (MergeTrackNotFoundError, MergeArtistNotFoundError):
            return _merge_problem(404, "No encontrado", "not_found", f"Alguno de los {noun.plural} no existe.", request_id)
        except MergeSameArtistError:
            return _same_entity_problem(noun, request_id)
        except MergeMbidConflictError:
            return _merge_problem(
                409,
                "Conflicto",
                "merge.mbid_conflict",
                "Los dos artistas tienen un MBID de MusicBrainz distinto: no son el mismo artista.",
                request_id,
            )
        except MergeStaleError:
            return _merge_problem(
                409, "Conflicto", "merge.stale", f"Alguno de los {noun.plural} ya está fusionado.", request_id
            )
        except MergeBusyError as busy:
            # Solo el SQLSTATE: un interbloqueo recurrente (40P01) tiene que verse; el mensaje de PostgreSQL, no (H8).
            logger.warning(
                # El `kind` crudo y no la palabra declinada: un log no necesita concordar en genero, y
                # sustituir el plural dejaba «pistas ocupados».
                "admin.catalog.duplicates: ocupado (kind=%s, request_id=%s, sqlstate=%s)",
                kind,
                request_id,
                busy.sqlstate,
            )
            return _merge_problem(
                409, "Conflicto", "merge.busy", f"Los {noun.plural} están ocupados. Inténtalo de nuevo.", request_id
            )
        except MergeInvalidRequestError:
            return _merge_problem(
                400, "Petición inválida", "merge.invalid_request", "Los argumentos del merge no son válidos.", request_id
            )
        except MergeConflictError:
            return _merge_problem(
                409, "Conflicto", "merge.conflict", "Couldn't merge. Nothing was changed.", request_id
            )
        except TrackMergeDeniedError as exc:
            raise PermissionDeniedError(Permission.CATALOG_CORRECT) from exc
        except MergeAuditMissingError:
            # Defecto de Melora, no del usuario: la ruta no escribio la auditoria que la funcion exige.
            logger.error("admin.catalog.merge: falta la auditoria del merge sqlstate=P0M20 (request_id=%s)", request_id)
            return _merge_problem(
                500,
                "Error interno",
                "internal_error",
                "Ha ocurrido un error inesperado. Consulta los registros del servidor con el request_id indicado.",
                request_id,
            )
        except DatabaseUnavailableError as exc:
            cause = exc.__cause__
            logger.error(
                "admin.catalog.merge: no se pudo fusionar (request_id=%s, cause=%s, sqlstate=%s)",
                request_id,
                type(cause).__name__,
                None if cause is None else sqlstate_of(cause),
            )
            return _database_unavailable_response(request_id)
        return JSONResponse(
            content={
                "merge_id": str(result.merge_id),
                "survivor_id": str(result.survivor_id),
                "audio_outcome": result.audio_outcome,
                "download_cancelled": result.download_cancelled,
            }
        )

    async def change(
        request: Request, body: _DismissBody, session: AuthenticatedSession, *, dismiss: bool
    ) -> Response:
        request_id = getattr(request.state, "request_id", None)
        noun = _MERGE_NOUNS[body.kind]
        action = dismissal.dismiss if dismiss else dismissal.undismiss
        try:
            await action(
                actor_user_id=session.user_id,
                actor_session_id=session.session_id,
                a_id=body.a_id,
                b_id=body.b_id,
                kind=body.kind,
            )
        except SameTrackError:
            return problem_response(
                status_code=422,
                title="Datos inválidos",
                code="validation_error",
                detail=noun.same_entity_detail,
                request_id=request_id,
                extra={"errors": [{"field": "b_id", "code": "same_as_a_id"}]},
            )
        except TrackNotFoundError:
            return problem_response(
                status_code=404,
                title="No encontrado",
                code="not_found",
                detail=noun.dismiss_missing_detail,
                request_id=request_id,
            )
        except DuplicateDismissalDeniedError as exc:
            raise PermissionDeniedError(Permission.CATALOG_CORRECT) from exc
        except MergeBusyError as busy:
            # Solo el SQLSTATE: un interbloqueo recurrente (40P01) tiene que verse; el mensaje de PostgreSQL, no (H8).
            logger.warning(
                # El `kind` crudo y no la palabra declinada: un log no necesita concordar en genero, y
                # sustituir el plural dejaba «pistas ocupados».
                "admin.catalog.duplicates: ocupado (kind=%s, request_id=%s, sqlstate=%s)",
                body.kind,
                request_id,
                busy.sqlstate,
            )
            return _merge_problem(409, "Conflicto", "merge.busy", noun.busy_detail, request_id)
        except DatabaseUnavailableError as exc:
            cause = exc.__cause__
            logger.error(
                "admin.catalog.duplicates: no se pudo cambiar ni auditar el descarte "
                "(request_id=%s, cause=%s, sqlstate=%s)",
                request_id,
                type(cause).__name__,
                getattr(getattr(cause, "orig", None), "sqlstate", None),
            )
            return _database_unavailable_response(request_id)
        return Response(status_code=204)

    @router.post(
        _DUPLICATES_PATH + "/dismiss",
        include_in_schema=False,
        status_code=204,
        **requires_permission(Permission.CATALOG_CORRECT),
    )
    async def dismiss_pair(
        request: Request, body: _DismissBody, session: AuthenticatedSession = Depends(require_session)
    ) -> Response:
        return await change(request, body, session, dismiss=True)

    @router.post(
        _DUPLICATES_PATH + "/undismiss",
        include_in_schema=False,
        status_code=204,
        **requires_permission(Permission.CATALOG_CORRECT),
    )
    async def undismiss_pair(
        request: Request, body: _DismissBody, session: AuthenticatedSession = Depends(require_session)
    ) -> Response:
        return await change(request, body, session, dismiss=False)

    return router
