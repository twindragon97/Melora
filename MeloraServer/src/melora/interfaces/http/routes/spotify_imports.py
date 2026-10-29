"""`/api/v1/me/spotify-imports` (M20 S4, `docs/specifications/m20-spotify-import.md` §1.2-§1.4, §9).

Traduce HTTP sobre `PlaylistImportService`. Dos reglas del contrato que conviene tener a la
vista: `POST` no lee de Spotify (responde 202 con el trabajo en `reading`; lee el runner), y los
campos propios de un error (`already_imported`, `kind`) van en la raíz del `problem+json`.

Ni la URL pegada ni el token se registran: sólo códigos de error.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Awaitable, Callable
from datetime import datetime

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy.exc import SQLAlchemyError

from melora.identity.permission_store import PermissionStore
from melora.identity.permissions import Permission, Role
from melora.identity.session_validation import AuthenticatedSession
from melora.interfaces.http.authentication import require_session
from melora.interfaces.http.artwork_serving import ArtworkServing, external_source, touch_task_of
from melora.interfaces.http.authorization import require_permission
from melora.interfaces.http.capability import requires_permission, requires_session_only
from melora.interfaces.http.routes.albums import canonical_ref_of_browse_id
from melora.interfaces.http.routes.external_library import PROVIDER_RETRY_AFTER_S
from melora.interfaces.http.spotify_track_link import SpotifyTrackLinkService, TrackLinkOutcome
from melora.interfaces.http.spotify_album_link import (
    AlbumLinkError,
    LinkFailure,
    LinkOutcome,
    SpotifyAlbumLinkService,
)
from melora.library.external_album_save import (
    ALBUM_IMPORT_DAILY_CAP_ERROR_CODE,
    ALBUM_IMPORT_DAILY_CAP_HTTP_STATUS,
)
from melora.interfaces.http.problem_json import problem_response
from melora.interfaces.http.rate_limit import RETRY_AFTER_HEADER
from melora.interfaces.http.refresh_session_rate_limit import RefreshSessionRateLimiter
from melora.interfaces.http.routes.playlists import write_failure_response
from melora.interfaces.http.routes.search import database_unavailable_response, request_id_of
from melora.library.models import WriteStatus
from melora.library.playlist_import_service import (
    ERROR_MAP,
    TOO_MANY_ACTIVE_RETRY_AFTER_SECONDS,
    AlreadyImportedError,
    DownloadForbiddenError,
    PlaylistImportService,
    PlaylistLimitError,
    TooManyActiveError,
    WrongKindError,
)
from melora.library.playlist_import_store import AlreadyImported, ImportRecord
from melora.platform.errors import DatabaseUnavailableError
from melora.platform.timestamps import format_contract_timestamp
from melora.providers.playlist_import import PlaylistHead, PlaylistImportError
from melora.providers.spotify_import import (
    SpotifyKind,
    is_personalized_mix,
    parse_spotify_url,
    spotify_playlist_url,
)

logger = logging.getLogger(__name__)

IMPORTS_PATH = "/api/v1/me/spotify-imports"
_CODE_PREFIX = "spotify_import."
#: Tope de la URL pegada en el cuerpo; el recorte fino (512) lo aplica `parse_spotify_url`.
_URL_FIELD_MAX_LENGTH = 4096


class PreviewBody(BaseModel):
    model_config = {"extra": "forbid"}

    url: str = Field(min_length=1, max_length=_URL_FIELD_MAX_LENGTH)


class CreateImportBody(BaseModel):
    model_config = {"extra": "forbid"}

    url: str = Field(min_length=1, max_length=_URL_FIELD_MAX_LENGTH)
    download: bool = True
    allow_duplicate: bool = False


def _timestamp(value: datetime | None) -> str | None:
    return None if value is None else format_contract_timestamp(value)


def _already_imported_body(existing: list[AlreadyImported]) -> list[dict[str, object]]:
    return [
        {
            "playlist_id": str(item.playlist_id),
            "name": item.name,
            "imported_at": format_contract_timestamp(item.imported_at),
        }
        for item in existing
    ]


def preview_body(
    head: PlaylistHead, existing: list[AlreadyImported], can_download: bool
) -> dict[str, object]:
    return {
        "kind": "playlist",
        "spotify_id": head.source_id,
        "name": head.name,
        "name_truncated": head.name_truncated,
        "description": head.description,
        "description_truncated": head.description_truncated,
        "owner_name": head.owner_name,
        "total": head.declared_total,
        "skipped_local": head.skipped_local,
        "skipped_episode": head.skipped_episode,
        "is_personalized_mix": head.is_personalized_mix,
        "sample": [
            {"title": track.title, "artists": list(track.artists), "duration_ms": track.duration_ms}
            for track in head.sample
        ],
        "already_imported": _already_imported_body(existing),
        "can_download": can_download,
    }


def paused_until_of(request: Request, user_id: uuid.UUID, record: ImportRecord) -> datetime | None:
    """Hasta cuándo el runner salta a este usuario por el tope diario (§2.5), si le quedan filas.

    El runner puede no existir (aplicaciones de prueba): entonces no hay pausa que contar.
    """
    runner = getattr(request.app.state, "playlist_import_runner", None)
    if runner is None or record.counts.pending == 0:
        return None
    return runner.paused_until(user_id)


def import_body(record: ImportRecord, paused_until: datetime | None = None) -> dict[str, object]:
    counts = record.counts
    reading = record.state == "reading"
    return {
        "id": str(record.id),
        "state": record.state,
        "failure_class": record.failure_class,
        "spotify_id": record.origin_external_id,
        "spotify_url": spotify_playlist_url(record.origin_external_id),
        "playlist_id": None if record.playlist_id is None else str(record.playlist_id),
        "name": record.playlist_name,
        "download_requested": record.download_requested,
        "bulk_id": None if record.bulk_id is None else str(record.bulk_id),
        "is_personalized_mix": is_personalized_mix(record.origin_external_id),
        "counts": {
            "total": None if reading else record.source_total,
            "skipped_local": record.skipped_local,
            "skipped_episode": record.skipped_episode,
            "matched": counts.matched,
            "already_on_server": counts.already_on_server,
            "downloaded": counts.downloaded,
            "pending": counts.pending,
            "needs_pick": counts.needs_pick,
            "not_found": counts.not_found,
            "download_failed": counts.download_failed,
        },
        "paused_until": _timestamp(paused_until),
        "created_at": _timestamp(record.created_at),
        "finished_at": _timestamp(record.finished_at),
    }


def _problem(
    status_code: int,
    code: str,
    request_id: str | None,
    *,
    title: str,
    retry_after_s: int | None = None,
    extra: dict[str, object] | None = None,
) -> JSONResponse:
    response = problem_response(
        status_code=status_code,
        title=title,
        code=_CODE_PREFIX + code,
        detail=title,
        request_id=request_id,
        retry_after_s=retry_after_s,
        extra=extra,
    )
    if retry_after_s is not None:
        response.headers[RETRY_AFTER_HEADER] = str(retry_after_s)
    return response


def _provider_error_response(error: PlaylistImportError, request_id: str | None) -> JSONResponse:
    mapping = ERROR_MAP[error.code]
    return _problem(
        mapping.http_status, mapping.problem_code, request_id, title="Importación no disponible"
    )


def _wrong_kind_response(error: WrongKindError, request_id: str | None) -> JSONResponse:
    return _problem(
        422, "wrong_kind", request_id, title="Ese enlace no es una playlist",
        extra={"kind": error.kind.value},
    )


def _not_found_response(request_id: str | None) -> JSONResponse:
    return _problem(404, "not_found", request_id, title="La importación no existe")


_LINK_FAILURE_RESPONSES = {
    LinkFailure.UNAVAILABLE: (503, "provider_unavailable", "No se pudo leer el álbum en el proveedor."),
    LinkFailure.ALBUM_GONE: (404, "not_found", "El álbum no existe en el proveedor."),
    LinkFailure.NOT_IMPORTABLE: (422, "library.album_not_importable", "Este álbum no se puede guardar en la biblioteca."),
}


def _album_link_failure_response(error: AlbumLinkError, request_id: str | None) -> JSONResponse:
    """Mismos códigos que `PUT /me/library/external-albums` para que el cliente los trate igual."""
    if error.failure is LinkFailure.RATE_LIMITED:
        response = problem_response(
            status_code=429, title="Demasiadas peticiones", code="external.rate_limited",
            detail="El proveedor está limitado. Inténtalo de nuevo en un momento.",
            request_id=request_id, retry_after_s=PROVIDER_RETRY_AFTER_S,
        )
        response.headers[RETRY_AFTER_HEADER] = str(PROVIDER_RETRY_AFTER_S)
        return response
    if error.failure is LinkFailure.DAILY_CAP:
        return problem_response(
            status_code=ALBUM_IMPORT_DAILY_CAP_HTTP_STATUS, title="Tope diario alcanzado",
            code=ALBUM_IMPORT_DAILY_CAP_ERROR_CODE,
            detail="Has alcanzado el límite diario de álbumes importados.",
            request_id=request_id, extra={"limit": error.limit},
        )
    status_code, code, detail = _LINK_FAILURE_RESPONSES[error.failure]
    return problem_response(
        status_code=status_code, title="No se pudo guardar el álbum", code=code, detail=detail,
        request_id=request_id,
    )


def _add_album_route(
    router: APIRouter,
    service: PlaylistImportService,
    album_link: SpotifyAlbumLinkService,
    artwork: ArtworkServing | None,
    require_downloads_request: Callable[..., Awaitable[object]],
) -> None:
    @router.post(
        IMPORTS_PATH + "/album",
        include_in_schema=False,
        **requires_permission(Permission.LIBRARY_MANAGE_OWN),
    )
    async def post_album(
        request: Request,
        body: PreviewBody,
        session: AuthenticatedSession = Depends(require_session),
    ) -> JSONResponse:
        request_id = request_id_of(request)
        try:
            head = await service.read_album_head(body.url)
            found = await album_link.find(session.user_id, head)
            if found.outcome is LinkOutcome.NOT_FOUND:
                return _problem(
                    404, "album_not_found", request_id, title="No encontramos ese álbum en YouTube Music"
                )
            if found.outcome is LinkOutcome.SAVED:
                assert found.browse_id is not None
                await album_link.save(
                    session.user_id,
                    session.session_id,
                    found.browse_id,
                    lambda: _require(require_downloads_request, request, session),
                )
                return JSONResponse(
                    status_code=200,
                    content={"outcome": "saved", "album_ref": canonical_ref_of_browse_id(found.browse_id)},
                )
            request_artwork = (
                None
                if artwork is None
                else await artwork.load(
                    session,
                    external_sources=[external_source(album.images, "cover") for album in found.candidates],
                )
            )
            return JSONResponse(
                background=touch_task_of(artwork, request_artwork),
                status_code=200,
                content={
                    "outcome": "choose",
                    "candidates": [
                        {
                            "browse_id": album.browse_id,
                            "title": album.title,
                            "artists": list(album.artists),
                            "year": album.year,
                            "track_count": None,
                            "artwork": None
                            if request_artwork is None
                            else request_artwork.external_artwork(album.images, "cover"),
                        }
                        for album in found.candidates
                    ],
                },
            )
        except WrongKindError as error:
            return _problem(
                422, "wrong_kind", request_id, title="Ese enlace no es un álbum",
                extra={"kind": error.kind.value},
            )
        except PlaylistImportError as error:
            return _provider_error_response(error, request_id)
        except AlbumLinkError as error:
            return _album_link_failure_response(error, request_id)
        except (OSError, SQLAlchemyError, DatabaseUnavailableError):
            logger.error("spotify_imports: base de datos no disponible (request_id=%s)", request_id)
            return database_unavailable_response(request_id)


def _add_track_route(
    router: APIRouter,
    track_link: SpotifyTrackLinkService,
    require_downloads_request: Callable[..., Awaitable[object]],
) -> None:
    @router.post(IMPORTS_PATH + "/track", include_in_schema=False, **requires_session_only())
    async def post_track(
        request: Request,
        body: PreviewBody,
        session: AuthenticatedSession = Depends(require_session),
    ) -> JSONResponse:
        request_id = request_id_of(request)
        try:
            ref = parse_spotify_url(body.url)
            if ref.kind is not SpotifyKind.TRACK:
                raise WrongKindError(ref.kind)
            result = await track_link.link(
                session,
                ref.source_id,
                lambda: _require(require_downloads_request, request, session),
            )
        except WrongKindError as error:
            return _problem(
                422, "wrong_kind", request_id, title="Ese enlace no es una canción",
                extra={"kind": error.kind.value},
            )
        except PlaylistImportError as error:
            return _provider_error_response(error, request_id)
        except (OSError, SQLAlchemyError, DatabaseUnavailableError):
            logger.error("spotify_imports: base de datos no disponible (request_id=%s)", request_id)
            return database_unavailable_response(request_id)
        if result.outcome is TrackLinkOutcome.OPEN:
            return JSONResponse(status_code=200, content={"outcome": "open", "row": result.row})
        if result.outcome is TrackLinkOutcome.PICK:
            return JSONResponse(
                status_code=200,
                content={"outcome": "pick", "resolution_id": str(result.resolution_id)},
            )
        if result.outcome is TrackLinkOutcome.NOT_FOUND:
            return _problem(
                404, "track_not_found", request_id, title="No encontramos esa canción en YouTube Music"
            )
        if result.outcome is TrackLinkOutcome.DAILY_LIMIT:
            return _problem(
                429, "daily_limit", request_id, title="Has alcanzado el límite diario",
                retry_after_s=result.retry_after_s,
            )
        if result.outcome is TrackLinkOutcome.RATE_LIMITED:
            response = problem_response(
                status_code=429, title="Demasiadas peticiones", code="external.rate_limited",
                detail="El proveedor está limitado. Inténtalo de nuevo en un momento.",
                request_id=request_id, retry_after_s=PROVIDER_RETRY_AFTER_S,
            )
            response.headers[RETRY_AFTER_HEADER] = str(PROVIDER_RETRY_AFTER_S)
            return response
        return problem_response(
            status_code=503, title="No se pudo identificar la canción", code="provider_unavailable",
            detail="No se pudo identificar la canción en el proveedor.", request_id=request_id,
            retry_after_s=result.retry_after_s,
        )


async def _require(
    guard: Callable[..., Awaitable[object]], request: Request, session: AuthenticatedSession
) -> None:
    await guard(request, session)


def build_spotify_imports_router(
    service: PlaylistImportService,
    permission_store: PermissionStore,
    preview_rate_limiter: RefreshSessionRateLimiter,
    album_link: SpotifyAlbumLinkService | None = None,
    track_link: SpotifyTrackLinkService | None = None,
    artwork: ArtworkServing | None = None,
) -> APIRouter:
    router = APIRouter()
    require_downloads_request = require_permission(Permission.DOWNLOADS_REQUEST)

    async def _can_download(session: AuthenticatedSession) -> bool:
        effective = await permission_store.load(session.user_id, Role(session.role))
        return Permission.DOWNLOADS_REQUEST in effective.permissions

    @router.post(
        IMPORTS_PATH + "/preview",
        include_in_schema=False,
        **requires_permission(Permission.PLAYLISTS_MANAGE_OWN),
    )
    async def post_preview(
        request: Request,
        body: PreviewBody,
        session: AuthenticatedSession = Depends(require_session),
    ) -> JSONResponse:
        request_id = request_id_of(request)
        allowed, retry_after_s = preview_rate_limiter.hit(str(session.user_id))
        if not allowed:
            return _problem(
                429, "too_many_requests", request_id, title="Demasiadas vistas previas",
                retry_after_s=retry_after_s,
            )
        try:
            result = await service.preview(session.user_id, body.url)
            can_download = await _can_download(session)
        except WrongKindError as error:
            return _wrong_kind_response(error, request_id)
        except PlaylistImportError as error:
            return _provider_error_response(error, request_id)
        except (OSError, SQLAlchemyError, DatabaseUnavailableError):
            logger.error("spotify_imports: base de datos no disponible (request_id=%s)", request_id)
            return database_unavailable_response(request_id)
        return JSONResponse(
            status_code=200,
            content=preview_body(result.head, result.already_imported, can_download),
        )

    @router.post(
        IMPORTS_PATH,
        include_in_schema=False,
        **requires_permission(Permission.PLAYLISTS_MANAGE_OWN),
    )
    async def post_import(
        request: Request,
        body: CreateImportBody,
        session: AuthenticatedSession = Depends(require_session),
    ) -> JSONResponse:
        request_id = request_id_of(request)
        try:
            record = await service.start(
                session.user_id,
                body.url,
                download=body.download,
                allow_duplicate=body.allow_duplicate,
                can_download=await _can_download(session),
            )
        except WrongKindError as error:
            return _wrong_kind_response(error, request_id)
        except PlaylistImportError as error:
            return _provider_error_response(error, request_id)
        except DownloadForbiddenError:
            return _problem(
                403, "download_forbidden", request_id, title="No puedes pedir descargas"
            )
        except PlaylistLimitError:
            return write_failure_response(WriteStatus.LIMIT_REACHED, request_id)
        except TooManyActiveError:
            return _problem(
                429, "too_many_active", request_id, title="Ya tienes importaciones en curso",
                retry_after_s=TOO_MANY_ACTIVE_RETRY_AFTER_SECONDS,
            )
        except AlreadyImportedError as error:
            return _problem(
                409, "already_imported", request_id, title="Ya importaste esa playlist",
                extra={"already_imported": _already_imported_body(error.existing)},
            )
        except (OSError, SQLAlchemyError, DatabaseUnavailableError):
            logger.error("spotify_imports: base de datos no disponible (request_id=%s)", request_id)
            return database_unavailable_response(request_id)
        return JSONResponse(
            status_code=202,
            content=import_body(record),
            headers={"Location": f"{IMPORTS_PATH}/{record.id}"},
        )

    if album_link is not None:
        _add_album_route(router, service, album_link, artwork, require_downloads_request)
    if track_link is not None:
        _add_track_route(router, track_link, require_downloads_request)

    @router.get(IMPORTS_PATH, include_in_schema=False, **requires_session_only())
    async def get_imports(
        request: Request,
        active: bool = Query(default=False),
        session: AuthenticatedSession = Depends(require_session),
    ) -> JSONResponse:
        try:
            records = await service.list_imports(session.user_id, active_only=active)
        except (OSError, SQLAlchemyError, DatabaseUnavailableError):
            return database_unavailable_response(request_id_of(request))
        items = [import_body(r, paused_until_of(request, session.user_id, r)) for r in records]
        return JSONResponse(status_code=200, content={"items": items})

    @router.get(IMPORTS_PATH + "/{import_id}", include_in_schema=False, **requires_session_only())
    async def get_import(
        request: Request,
        import_id: uuid.UUID,
        session: AuthenticatedSession = Depends(require_session),
    ) -> JSONResponse:
        request_id = request_id_of(request)
        try:
            record = await service.get(session.user_id, import_id)
        except (OSError, SQLAlchemyError, DatabaseUnavailableError):
            return database_unavailable_response(request_id)
        if record is None:
            return _not_found_response(request_id)
        paused_until = paused_until_of(request, session.user_id, record)
        return JSONResponse(status_code=200, content=import_body(record, paused_until))

    return router
