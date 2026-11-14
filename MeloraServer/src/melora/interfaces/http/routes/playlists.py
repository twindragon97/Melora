"""Rutas de lectura de playlists (M9 S3, `m9-playlists.md` §2.2).

`GET /api/v1/me/playlists` y `GET /api/v1/me/playlists/{playlist_id}`. Solo
sesión de usuario: el `user_id` sale de la sesión. `melora/library` devuelve
registros; **esta ruta compone** las filas con la misma función que el
catálogo y el historial (`local_track_row`), así que la disponibilidad es la del
usuario que mira (D-83).

Escrituras (S4): `POST`, `PATCH`, `DELETE` exigen `playlists.manage.own`, un
limitador por usuario y, en `PATCH`, `If-Match` (428 si falta, 409 si es vieja).
El tope de 8 KiB del cuerpo lo aplica `RequestBodyLimitMiddleware` antes de que
nada lea el cuerpo.

Ajena, borrada e inexistente dan el mismo 404 (§2.5). La visibilidad D-150 se
comprobó al añadir (§2.2.2), así que aquí no se vuelve a filtrar: una pista
que estuvo en la playlist sigue saliendo.

Privacidad: ningún registro lleva nombre, descripción ni ids de pista.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Sequence
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine

from melora.data.versioned_read import versioned_read
from melora.identity.permission_store import PermissionStore, UnknownUserError
from melora.identity.permissions import Permission, Role
from melora.identity.session_validation import AuthenticatedSession
from melora.interfaces.http.artwork_serving import ArtworkServing, RequestArtwork, touch_task_of
from melora.interfaces.http.authentication import require_session
from melora.interfaces.http.capability import requires_permission, requires_session_only
from melora.interfaces.http.listen_visibility import is_track_addable_by_user
from melora.interfaces.http.local_track_metadata import (
    LocalTrackMetadata,
    load_local_track_metadata,
)
from melora.interfaces.http.list_bulk import ListBulkInfo, load_list_bulk_info, playlist_source
from melora.interfaces.http.local_track_search import TrackProjection, load_track_projections
from melora.interfaces.http.progress_cache_access import progress_cache_of
from melora.interfaces.http.track_row import download_summary
from melora.interfaces.http.problem_json import problem_response
from melora.interfaces.http.rate_limit import RETRY_AFTER_HEADER
from melora.interfaces.http.refresh_session_rate_limit import RefreshSessionRateLimiter
from melora.interfaces.http.routes.search import (
    database_unavailable_response,
    local_track_row,
    request_id_of,
)
from melora.library.like_store import load_user_states
from melora.library.models import (
    ActiveImport,
    PlaylistChanges,
    PlaylistDetail,
    PlaylistItemRecord,
    PlaylistOrigin,
    PlaylistSummary,
    TrackUserState,
    UnresolvedItemRecord,
    WriteOutcome,
    WriteStatus,
)
from melora.library.playlist_store import (
    add_item,
    create_playlist,
    delete_playlist,
    get_playlist,
    list_playlists,
    move_item,
    remove_item,
    update_playlist,
)
from melora.library.rules import (
    MAX_ITEMS_PER_PLAYLIST,
    MAX_PLAYLISTS_PER_USER,
    CleanedText,
    clean_description,
    clean_name,
)
from melora.platform.errors import DatabaseUnavailableError
from melora.platform.live_track import lock_live_track_id
from melora.platform.timestamps import format_contract_timestamp
from melora.providers.spotify_import import spotify_playlist_url

logger = logging.getLogger(__name__)

PLAYLISTS_PATH = "/api/v1/me/playlists"
_PATH = PLAYLISTS_PATH
#: Mayor cuerpo válido: nombre de 100 + descripción de 300 caracteres (§2.2).
PLAYLIST_WRITE_BODY_LIMIT_BYTES = 8 * 1024

# Una revisión entre comillas, fuerte: `*` y los débiles (`W/"7"`) no se aceptan.
_IF_MATCH_PATTERN = re.compile(r'^"(\d{1,18})"$')


class CreatePlaylistBody(BaseModel):
    model_config = {"extra": "forbid"}

    name: str
    description: str | None = None
    initial_track_id: UUID | None = None


class UpdatePlaylistBody(BaseModel):
    model_config = {"extra": "forbid"}

    name: str | None = None
    description: str | None = None


class AddItemBody(BaseModel):
    model_config = {"extra": "forbid"}

    track_id: UUID
    allow_duplicate: bool = Field(default=False, strict=True)


class MoveItemBody(BaseModel):
    model_config = {"extra": "forbid"}

    to_index: int = Field(strict=True)


def revision_response(
    status_code: int, outcome: WriteOutcome, request_id: str | None, content: dict[str, object]
) -> JSONResponse:
    """Respuesta de escritura de ítems: cuerpo con `revision` y `ETag`."""
    if outcome.status is not WriteStatus.OK:
        return write_failure_response(outcome.status, request_id)
    assert outcome.revision is not None, "el store devolvió OK sin revisión"
    return JSONResponse(
        status_code=status_code,
        content={**content, "revision": outcome.revision},
        headers={"ETag": f'"{outcome.revision}"'},
    )


def parse_if_match(header: str | None) -> int | None:
    """Revisión de un `If-Match: "<n>"`, o None si falta o no es una usable."""
    if header is None:
        return None
    match = _IF_MATCH_PATTERN.match(header.strip())
    return None if match is None else int(match.group(1))


_FAILURE_RESPONSES: dict[WriteStatus, tuple[int, str, str, str]] = {
    WriteStatus.NOT_FOUND: (404, "No encontrada", "playlist.not_found", "La playlist no existe."),
    WriteStatus.REVISION_CONFLICT: (
        409,
        "Conflicto",
        "conflict.playlist_revision",
        "La playlist ha cambiado desde que se leyó.",
    ),
    WriteStatus.UNKNOWN_TRACK: (
        422,
        "Solicitud no válida",
        "playlist.unknown_track",
        "La pista no existe.",
    ),
    WriteStatus.LIMIT_REACHED: (
        409,
        "Conflicto",
        "playlist.limit_reached",
        "Se alcanzó el máximo permitido.",
    ),
    WriteStatus.ALREADY_PRESENT: (
        409,
        "Conflicto",
        "playlist.track_already_present",
        "La pista ya está en la playlist.",
    ),
    WriteStatus.ITEM_NOT_FOUND: (
        404,
        "No encontrada",
        "playlist.item_not_found",
        "El ítem no está en la playlist.",
    ),
    WriteStatus.INDEX_OUT_OF_RANGE: (
        422,
        "Solicitud no válida",
        "playlist.index_out_of_range",
        "La posición está fuera de rango.",
    ),
}


def write_failure_response(status: WriteStatus, request_id: str | None) -> JSONResponse:
    """Respuesta de error de un `WriteStatus` que no es `OK`."""
    status_code, title, code, detail = _FAILURE_RESPONSES[status]
    return problem_response(
        status_code=status_code, title=title, code=code, detail=detail, request_id=request_id
    )


def _invalid_text_response(request_id: str | None, field: str) -> JSONResponse:
    return problem_response(
        status_code=422,
        title="Solicitud no válida",
        code="validation_error",
        detail=f"El campo {field} no es válido.",
        request_id=request_id,
    )


def _empty_update_response(request_id: str | None) -> JSONResponse:
    return problem_response(
        status_code=422,
        title="Solicitud no válida",
        code="validation_error",
        detail="Indica al menos un campo: name o description.",
        request_id=request_id,
    )


def _if_match_required_response(request_id: str | None) -> JSONResponse:
    return problem_response(
        status_code=428,
        title="Precondición requerida",
        code="precondition.if_match_required",
        detail='Hace falta una cabecera If-Match con la revisión, p. ej. "7".',
        request_id=request_id,
    )


def rate_limited_response(request_id: str | None, retry_after_s: int) -> JSONResponse:
    response = problem_response(
        status_code=429,
        title="Demasiadas peticiones",
        code="rate_limited",
        detail="Demasiados cambios en tus playlists. Inténtalo de nuevo en un momento.",
        request_id=request_id,
        retry_after_s=retry_after_s,
    )
    response.headers[RETRY_AFTER_HEADER] = str(retry_after_s)
    return response


def _outcome_summary_response(
    status_code: int,
    outcome: WriteOutcome,
    request_id: str | None,
    request_artwork: RequestArtwork | None = None,
    artwork: ArtworkServing | None = None,
) -> JSONResponse:
    """Crear no pasa carátulas (lista recién creada: sin teselas, sin consulta); `PATCH` sí."""
    if outcome.status is not WriteStatus.OK:
        return write_failure_response(outcome.status, request_id)
    assert outcome.playlist is not None, "el store devolvió OK sin playlist"
    tiles = [] if request_artwork is None else request_artwork.playlist_tiles_of(outcome.playlist.id)
    return JSONResponse(
        status_code=status_code,
        content=playlist_summary_body(outcome.playlist, tiles),
        headers={"ETag": f'"{outcome.playlist.revision}"'},
        background=touch_task_of(artwork, request_artwork),
    )


def clean_changes(fields_set: set[str], name: str | None, description: str | None) -> (
    PlaylistChanges | str
):
    """Cambios limpios de un PATCH, o el nombre del campo inválido."""
    cleaned_name: CleanedText | None = None
    if "name" in fields_set:
        cleaned_name = clean_name(name) if name is not None else None
        if cleaned_name is None or cleaned_name.problem is not None:
            return "name"
    cleaned_description: CleanedText | None = None
    if "description" in fields_set:
        cleaned_description = clean_description(description)
        if cleaned_description.problem is not None:
            return "description"
    if cleaned_name is None and cleaned_description is None:
        return "name"
    return PlaylistChanges(
        name=None if cleaned_name is None else cleaned_name.value,
        description=None if cleaned_description is None else cleaned_description.value,
        changes_description=cleaned_description is not None,
    )


_ORIGIN_URL_BUILDERS = {"spotify": spotify_playlist_url}


def _origin_body(origin: PlaylistOrigin | None) -> dict[str, object] | None:
    """Origen de una playlist importada; la URL canónica se deriva del id (ADR-0032 §1)."""
    if origin is None:
        return None
    return {
        "provider": origin.provider,
        "url": _ORIGIN_URL_BUILDERS[origin.provider](origin.external_id),
        "imported_at": format_contract_timestamp(origin.imported_at),
    }


def _unresolved_item_body(record: UnresolvedItemRecord) -> dict[str, object]:
    return {
        "item_id": str(record.item_id),
        "added_at": format_contract_timestamp(record.added_at),
        # 1-based, el mismo espacio que `row.position` de `items`.
        "position": record.position + 1,
        "resolution_id": str(record.resolution_id),
        "status": record.status.value,
        "title": record.title,
        "artists": record.artists,
        "album": record.album,
        "duration_ms": record.duration_ms,
    }


def _active_import_body(active: ActiveImport | None) -> dict[str, object] | None:
    if active is None:
        return None
    return {
        "id": str(active.id),
        "state": active.state,
        "pending": active.pending,
        "total": active.total,
    }


def playlist_summary_body(
    summary: PlaylistSummary, artwork_tiles: list[dict[str, object]]
) -> dict[str, object]:
    """Resumen de §2.2.1. `artwork` es `null` en M9; `artwork_tiles` va siempre (M28)."""
    return {
        "id": str(summary.id),
        "name": summary.name,
        "description": summary.description,
        "track_count": summary.track_count,
        "unresolved_count": summary.unresolved_count,
        "origin": _origin_body(summary.origin),
        # Aparte de `origin` (importación de Spotify): siempre presente, `null` si no viene de un mix.
        "saved_from_mix": (
            None
            if summary.saved_from_mix is None
            else {"kind": summary.saved_from_mix.kind, "title": summary.saved_from_mix.title}
        ),
        "created_at": format_contract_timestamp(summary.created_at),
        "updated_at": format_contract_timestamp(summary.updated_at),
        "revision": summary.revision,
        "artwork": None,
        "artwork_tiles": artwork_tiles,
    }


def playlist_detail_body(
    detail: PlaylistDetail,
    metadata: dict[UUID, LocalTrackMetadata],
    projections: dict[UUID, TrackProjection],
    permissions: frozenset[Permission],
    user_states: dict[UUID, TrackUserState],
    bulk_info: ListBulkInfo,
    artwork: RequestArtwork | None = None,
) -> dict[str, object]:
    """Detalle de §2.2.2. Un ítem cuya pista no tiene metadatos se omite (FK
    `RESTRICT` lo hace imposible salvo carrera), mejor que un 500.

    `artwork` llega a las filas y a las teselas del resumen; su `artwork` sigue a `null`."""
    items: list[dict[str, object]] = []
    row_track_ids: list[UUID] = []
    total_duration_ms = 0
    for record in detail.items:
        track = metadata.get(record.track_id)
        if track is None:
            continue
        total_duration_ms += track.duration_ms
        row_track_ids.append(record.track_id)
        items.append(
            _item_body(
                record,
                track,
                projections[record.track_id],
                permissions,
                user_states[record.track_id],
                artwork,
            )
        )
    summary = detail.summary
    tiles = [] if artwork is None else artwork.playlist_tiles_of(summary.id)
    return {
        "playlist": {
            **playlist_summary_body(summary, tiles),
            "total_duration_ms": total_duration_ms,
        },
        "track_list": {
            "kind": "playlist",
            "id": str(summary.id),
            "supports_bulk_download": True,
            "revision": summary.revision,
        },
        "active_bulk": bulk_info.active_bulk,
        # Una fila por ítem: una pista repetida en la playlist cuenta dos veces.
        "download_summary": download_summary(
            [projections[track_id].availability for track_id in row_track_ids],
            cancelled=bulk_info.count_cancelled(
                (track_id, None, projections[track_id].availability) for track_id in row_track_ids
            ),
        ),
        "items": items,
        "unresolved_items": [_unresolved_item_body(record) for record in detail.unresolved_items],
        "active_import": _active_import_body(detail.active_import),
    }


def _item_body(
    record: PlaylistItemRecord,
    track: LocalTrackMetadata,
    projection: TrackProjection,
    permissions: frozenset[Permission],
    user_state: TrackUserState,
    artwork: RequestArtwork | None,
) -> dict[str, object]:
    return {
        "item_id": str(record.item_id),
        "added_at": format_contract_timestamp(record.added_at),
        "row": local_track_row(
            track,
            availability=projection.availability,
            audio=projection.audio,
            permissions=permissions,
            item_id=str(record.item_id),
            # La fila común es un ordinal 1-based (catálogo, búsqueda, historial); el índice 0-based es solo de `to_index`.
            position=record.position + 1,
            user_state=user_state,
            has_own_active_job=projection.has_own_active_job,
            can_reprioritize_own=projection.can_reprioritize_own,
            download_progress=projection.download_progress,
            artwork=artwork,
        ),
    }


def playlist_list_body(
    summaries: Sequence[PlaylistSummary], artwork: RequestArtwork | None = None
) -> dict[str, object]:
    return {
        "items": [
            playlist_summary_body(
                summary, [] if artwork is None else artwork.playlist_tiles_of(summary.id)
            )
            for summary in summaries
        ]
    }


def _not_found_response(request_id: str | None) -> JSONResponse:
    return problem_response(
        status_code=404,
        title="No encontrada",
        code="playlist.not_found",
        detail="La playlist no existe.",
        request_id=request_id,
    )


def build_playlists_router(
    engine: AsyncEngine,
    permission_store: PermissionStore,
    write_rate_limiter: RefreshSessionRateLimiter,
    *,
    max_playlists: int = MAX_PLAYLISTS_PER_USER,
    max_items: int = MAX_ITEMS_PER_PLAYLIST,
    artwork: ArtworkServing | None = None,
) -> APIRouter:
    """`artwork` (M27 S8c): sin él las carátulas de las filas del detalle siguen a `null`."""
    router = APIRouter()

    def _throttled(session: AuthenticatedSession, request_id: str | None) -> JSONResponse | None:
        allowed, retry_after_s = write_rate_limiter.hit(str(session.user_id))
        return None if allowed else rate_limited_response(request_id, retry_after_s)

    @router.get(_PATH, include_in_schema=False, **requires_session_only())
    async def get_playlists(
        request: Request, session: AuthenticatedSession = Depends(require_session)
    ) -> JSONResponse:
        try:
            async with engine.connect() as connection:
                summaries = await list_playlists(connection, session.user_id)
            request_artwork = (
                await artwork.load(session, playlist_ids=[summary.id for summary in summaries])
                if artwork is not None and summaries
                else None
            )
        except (OSError, SQLAlchemyError, DatabaseUnavailableError):
            logger.error("playlists: base de datos no disponible")
            return database_unavailable_response(request_id_of(request))
        return JSONResponse(
            status_code=200,
            content=playlist_list_body(summaries, request_artwork),
            background=touch_task_of(artwork, request_artwork),
        )

    @router.get(_PATH + "/{playlist_id}", include_in_schema=False, **requires_session_only())
    async def get_playlist_detail(
        request: Request,
        playlist_id: UUID,
        session: AuthenticatedSession = Depends(require_session),
    ) -> JSONResponse:
        request_id = request_id_of(request)
        try:
            async with engine.connect() as connection:
                detail = await get_playlist(connection, session.user_id, playlist_id)
                if detail is None:
                    return _not_found_response(request_id)
                track_ids = list(dict.fromkeys(item.track_id for item in detail.items))
                metadata = await load_local_track_metadata(connection, track_ids)
                # Una consulta por página; una pista repetida en la playlist cuenta una vez.
                user_states = await load_user_states(connection, session.user_id, track_ids)
            # La cabecera y los elementos se leen con `FOR SHARE`, que la
            # transacción `READ ONLY` de la versión rechaza: por eso la
            # proyección de descargas y la versión van en una transacción
            # nueva, después (spec m19 §1.2, ADR-0027 §4).
            async with versioned_read(engine, user_id=session.user_id) as (
                versioned_connection,
                version,
            ):
                projections = await load_track_projections(
                    versioned_connection,
                    user_id=session.user_id,
                    track_ids=track_ids,
                    progress_cache=progress_cache_of(request),
                )
                bulk_info = await load_list_bulk_info(
                    versioned_connection,
                    user_id=session.user_id,
                    source=playlist_source(playlist_id),
                )
            permissions: frozenset[Permission] = frozenset()
            if metadata:
                permissions = (
                    await permission_store.load(session.user_id, Role(session.role))
                ).permissions
            request_artwork = (
                None
                if artwork is None
                else await artwork.load(session, track_ids=track_ids, playlist_ids=[playlist_id])
            )
        except UnknownUserError:
            logger.warning("playlists: la cuenta ya no existe (request_id=%s)", request_id)
            return problem_response(
                status_code=401,
                title="No autenticado",
                code="auth.session_revoked",
                detail="La sesión ha terminado.",
                request_id=request_id,
            )
        except (OSError, SQLAlchemyError, DatabaseUnavailableError):
            logger.error("playlists: base de datos no disponible (request_id=%s)", request_id)
            return database_unavailable_response(request_id)

        body = playlist_detail_body(
            detail, metadata, projections, permissions, user_states, bulk_info, request_artwork
        )
        return JSONResponse(
            status_code=200,
            content={"version": version, **body},
            headers={"ETag": f'"{detail.summary.revision}"'},
            background=touch_task_of(artwork, request_artwork),
        )

    @router.post(
        _PATH, include_in_schema=False, **requires_permission(Permission.PLAYLISTS_MANAGE_OWN)
    )
    async def post_playlist(
        request: Request,
        body: CreatePlaylistBody,
        session: AuthenticatedSession = Depends(require_session),
    ) -> JSONResponse:
        request_id = request_id_of(request)
        if (throttled := _throttled(session, request_id)) is not None:
            return throttled
        name = clean_name(body.name)
        if name.problem is not None or name.value is None:
            return _invalid_text_response(request_id, "name")
        description = clean_description(body.description)
        if description.problem is not None:
            return _invalid_text_response(request_id, "description")

        try:
            async with engine.begin() as connection:
                track_id = body.initial_track_id
                if track_id is not None:
                    track_id = await lock_live_track_id(connection, track_id)
                # D-150: la misma función que la ingesta de `listen`; antes de escribir nada.
                if track_id is not None and not await is_track_addable_by_user(
                    connection, session.user_id, track_id
                ):
                    return write_failure_response(WriteStatus.UNKNOWN_TRACK, request_id)
                outcome = await create_playlist(
                    connection,
                    session.user_id,
                    name.value,
                    description.value,
                    track_id,
                    max_playlists=max_playlists,
                )
        except (OSError, SQLAlchemyError, DatabaseUnavailableError):
            logger.error("playlists: base de datos no disponible (request_id=%s)", request_id)
            return database_unavailable_response(request_id)
        return _outcome_summary_response(201, outcome, request_id)

    @router.patch(
        _PATH + "/{playlist_id}",
        include_in_schema=False,
        **requires_permission(Permission.PLAYLISTS_MANAGE_OWN),
    )
    async def patch_playlist(
        request: Request,
        playlist_id: UUID,
        body: UpdatePlaylistBody,
        if_match: str | None = Header(default=None),
        session: AuthenticatedSession = Depends(require_session),
    ) -> JSONResponse:
        request_id = request_id_of(request)
        if (throttled := _throttled(session, request_id)) is not None:
            return throttled
        expected_revision = parse_if_match(if_match)
        if expected_revision is None:
            return _if_match_required_response(request_id)
        if not body.model_fields_set:
            return _empty_update_response(request_id)
        changes = clean_changes(body.model_fields_set, body.name, body.description)
        if isinstance(changes, str):
            return _invalid_text_response(request_id, changes)

        try:
            async with engine.begin() as connection:
                outcome = await update_playlist(
                    connection, session.user_id, playlist_id, changes, expected_revision
                )
        except (OSError, SQLAlchemyError, DatabaseUnavailableError):
            logger.error("playlists: base de datos no disponible (request_id=%s)", request_id)
            return database_unavailable_response(request_id)
        # Renombrar no puede borrar la portada en el cliente: las teselas viajan también aquí.
        # La escritura ya está confirmada: si la carga falla, un 503 haría que el reintento con
        # el `If-Match` viejo acabase en 412; se responde 200 con `artwork_tiles: []`.
        request_artwork = None
        if artwork is not None and outcome.status is WriteStatus.OK:
            try:
                request_artwork = await artwork.load(session, playlist_ids=[playlist_id])
            except (OSError, SQLAlchemyError, DatabaseUnavailableError):
                logger.warning(
                    "playlists: teselas no disponibles tras confirmar la escritura (request_id=%s)",
                    request_id,
                )
        return _outcome_summary_response(200, outcome, request_id, request_artwork, artwork)

    @router.delete(
        _PATH + "/{playlist_id}",
        include_in_schema=False,
        **requires_permission(Permission.PLAYLISTS_MANAGE_OWN),
    )
    async def delete_playlist_route(
        request: Request,
        playlist_id: UUID,
        session: AuthenticatedSession = Depends(require_session),
    ) -> Response:
        request_id = request_id_of(request)
        if (throttled := _throttled(session, request_id)) is not None:
            return throttled
        try:
            async with engine.begin() as connection:
                outcome = await delete_playlist(connection, session.user_id, playlist_id)
        except (OSError, SQLAlchemyError, DatabaseUnavailableError):
            logger.error("playlists: base de datos no disponible (request_id=%s)", request_id)
            return database_unavailable_response(request_id)
        if outcome.status is not WriteStatus.OK:
            return write_failure_response(outcome.status, request_id)
        return Response(status_code=204)

    @router.post(
        _PATH + "/{playlist_id}/items",
        include_in_schema=False,
        **requires_permission(Permission.PLAYLISTS_MANAGE_OWN),
    )
    async def post_item(
        request: Request,
        playlist_id: UUID,
        body: AddItemBody,
        if_match: str | None = Header(default=None),
        session: AuthenticatedSession = Depends(require_session),
    ) -> JSONResponse:
        request_id = request_id_of(request)
        if (throttled := _throttled(session, request_id)) is not None:
            return throttled
        expected_revision = parse_if_match(if_match)
        if if_match is not None and expected_revision is None:
            return _if_match_required_response(request_id)

        try:
            async with engine.begin() as connection:
                # Con bloqueo (M24d §4.6): sustituye a la resolución del borde, que no esperaba al merge.
                track_id = await lock_live_track_id(connection, body.track_id)
                # D-150: inexistente y no visible dan lo mismo.
                if not await is_track_addable_by_user(connection, session.user_id, track_id):
                    return write_failure_response(WriteStatus.UNKNOWN_TRACK, request_id)
                outcome = await add_item(
                    connection,
                    session.user_id,
                    playlist_id,
                    track_id,
                    allow_duplicate=body.allow_duplicate,
                    expected_revision=expected_revision,
                    max_items=max_items,
                )
        except (OSError, SQLAlchemyError, DatabaseUnavailableError):
            logger.error("playlists: base de datos no disponible (request_id=%s)", request_id)
            return database_unavailable_response(request_id)
        if outcome.status is not WriteStatus.OK:
            return write_failure_response(outcome.status, request_id)
        assert outcome.item_id is not None, "el store devolvió OK sin ítem"
        return revision_response(
            201, outcome, request_id, {"item_id": str(outcome.item_id), "position": outcome.position}
        )

    @router.delete(
        _PATH + "/{playlist_id}/items/{item_id}",
        include_in_schema=False,
        **requires_permission(Permission.PLAYLISTS_MANAGE_OWN),
    )
    async def delete_item(
        request: Request,
        playlist_id: UUID,
        item_id: UUID,
        if_match: str | None = Header(default=None),
        session: AuthenticatedSession = Depends(require_session),
    ) -> Response:
        request_id = request_id_of(request)
        if (throttled := _throttled(session, request_id)) is not None:
            return throttled
        expected_revision = parse_if_match(if_match)
        if if_match is not None and expected_revision is None:
            return _if_match_required_response(request_id)

        try:
            async with engine.begin() as connection:
                outcome = await remove_item(
                    connection,
                    session.user_id,
                    playlist_id,
                    item_id,
                    expected_revision=expected_revision,
                )
        except (OSError, SQLAlchemyError, DatabaseUnavailableError):
            logger.error("playlists: base de datos no disponible (request_id=%s)", request_id)
            return database_unavailable_response(request_id)
        if outcome.status is not WriteStatus.OK:
            return write_failure_response(outcome.status, request_id)
        assert outcome.revision is not None, "el store devolvió OK sin revisión"
        return Response(status_code=204, headers={"ETag": f'"{outcome.revision}"'})

    @router.post(
        _PATH + "/{playlist_id}/items/{item_id}/move",
        include_in_schema=False,
        **requires_permission(Permission.PLAYLISTS_MANAGE_OWN),
    )
    async def move_playlist_item(
        request: Request,
        playlist_id: UUID,
        item_id: UUID,
        body: MoveItemBody,
        if_match: str | None = Header(default=None),
        session: AuthenticatedSession = Depends(require_session),
    ) -> JSONResponse:
        request_id = request_id_of(request)
        if (throttled := _throttled(session, request_id)) is not None:
            return throttled
        expected_revision = parse_if_match(if_match)
        if expected_revision is None:
            return _if_match_required_response(request_id)

        try:
            async with engine.begin() as connection:
                outcome = await move_item(
                    connection,
                    session.user_id,
                    playlist_id,
                    item_id,
                    body.to_index,
                    expected_revision=expected_revision,
                )
        except (OSError, SQLAlchemyError, DatabaseUnavailableError):
            logger.error("playlists: base de datos no disponible (request_id=%s)", request_id)
            return database_unavailable_response(request_id)
        return revision_response(200, outcome, request_id, {})

    return router
