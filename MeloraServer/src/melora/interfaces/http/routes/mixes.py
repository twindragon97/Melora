"""`GET /api/v1/me/mixes` y `GET /api/v1/me/mixes/{id}` (M23b S14, generation §8).

Sólo lectura y sólo del usuario de la sesión: el `user_id` sale de la sesión, nunca de la URL.
Un mix de otro usuario y uno inexistente dan el **mismo** `404`. Las filas del detalle son las
de playlist, historial y catálogo (`local_track_row`), así que un job ajeno se ve
`not_available` con Download (D-83). No hay paginación: un mix tiene como máximo 25 pistas.

**Privacidad.** Ningún registro lleva ids de mix ni de pista.
"""

from __future__ import annotations

import logging
import uuid
from datetime import UTC, date, datetime

from fastapi import APIRouter, Depends, Header, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine

from melora.data.versioned_read import versioned_read
from melora.identity.permission_store import PermissionStore, UnknownUserError
from melora.identity.permissions import Permission, Role
from melora.identity.session_validation import AuthenticatedSession
from melora.interfaces.http.artwork_serving import ArtworkServing, RequestArtwork, touch_task_of
from melora.acquisition.store import resolve_live_track_id
from melora.catalog.artist_identity import resolve_live_artist_id
from melora.interfaces.http.authentication import require_session
from melora.interfaces.http.capability import requires_permission, requires_session_only
from melora.interfaces.http.local_track_metadata import (
    LocalTrackMetadata,
    load_local_track_metadata,
)
from melora.interfaces.http.local_track_search import TrackProjection, load_track_projections
from melora.interfaces.http.problem_json import problem_response
from melora.interfaces.http.rate_limit import RETRY_AFTER_HEADER
from melora.interfaces.http.progress_cache_access import progress_cache_of
from melora.interfaces.http.routes.search import (
    database_unavailable_response,
    local_track_row,
    request_id_of,
)
from melora.library.like_store import load_user_states
from melora.interfaces.http.refresh_session_rate_limit import RefreshSessionRateLimiter
from melora.interfaces.http.routes.playlists import playlist_summary_body, rate_limited_response
from melora.library.models import TrackUserState
from melora.library.rules import MAX_PLAYLISTS_PER_USER
from melora.personalization.mix_reading import MixSummary, get_mix, list_mixes
from melora.personalization.mix_models import RadioEntryKind
from melora.personalization.mix_save import MixSaveStatus, save_mix_as_playlist
from melora.personalization.radio_request import (
    DEFAULT_RADIO_ON_DEMAND_DAILY_MAX,
    RADIO_ON_DEMAND_REQUESTS_PER_MINUTE,
    RadioStatus,
    request_radio,
)
from melora.platform.errors import DatabaseUnavailableError
from melora.platform.timestamps import format_contract_timestamp

logger = logging.getLogger(__name__)

_PATH = "/api/v1/me/mixes"
#: Espacio de nombres de los `item_id` de las filas: una pista puede repetirse, la posición no.
_ITEM_ID_NAMESPACE = uuid.UUID("5f0c6b0e-8d57-4d0e-9a53-6f3a2f1b7a11")
#: El dispositivo puede estar en otra zona horaria que el servidor (m23c §6).
LOCAL_DATE_TOLERANCE_DAYS = 1


def mix_summary_body(summary: MixSummary, artwork: RequestArtwork | None) -> dict[str, object]:
    return {
        "id": str(summary.id),
        "kind": summary.kind,
        "slot": summary.slot,
        "generated_at": format_contract_timestamp(summary.generated_at),
        "item_count": summary.item_count,
        "artist_names": list(summary.artist_names),
        "artwork": [] if artwork is None else artwork.mix_tiles_of(summary.id),
        # Los cuatro, siempre presentes (m23c §5.1): `title` y `seed` valen null, nunca faltan.
        "title": summary.title,
        "seed": None if summary.seed is None else {"kind": summary.seed[0], "name": summary.seed[1]},
        "origin": summary.origin,
        "is_filling": summary.is_filling,
    }


def _item_rows(
    summary: MixSummary,
    track_ids: list[uuid.UUID],
    metadata: dict[uuid.UUID, LocalTrackMetadata],
    projections: dict[uuid.UUID, TrackProjection],
    permissions: frozenset[Permission],
    user_states: dict[uuid.UUID, TrackUserState],
    artwork: RequestArtwork | None,
) -> list[dict[str, object]]:
    rows: list[dict[str, object]] = []
    for position, track_id in enumerate(track_ids):
        track = metadata.get(track_id)
        if track is None:
            continue
        projection = projections[track_id]
        rows.append(
            local_track_row(
                track,
                availability=projection.availability,
                audio=projection.audio,
                permissions=permissions,
                item_id=str(uuid.uuid5(_ITEM_ID_NAMESPACE, f"{summary.id}:{position}")),
                position=len(rows) + 1,
                # Indexado, no `.get`: una pista sin estado debe fallar, no emitir `false`.
                user_state=user_states[track_id],
                has_own_active_job=projection.has_own_active_job,
                can_reprioritize_own=projection.can_reprioritize_own,
                download_progress=projection.download_progress,
                artwork=artwork,
            )
        )
    return rows


def _not_found_response(request_id: str | None) -> JSONResponse:
    return problem_response(
        status_code=404,
        title="No encontrado",
        code="mix.not_found",
        detail="El mix no existe.",
        request_id=request_id,
    )


def _session_revoked_response(request_id: str | None) -> JSONResponse:
    return problem_response(
        status_code=401,
        title="No autenticado",
        code="auth.session_revoked",
        detail="La sesión ha terminado.",
        request_id=request_id,
    )


class SaveMixBody(BaseModel):
    model_config = {"extra": "forbid"}

    # Tope int4: la columna lo es, y un valor mayor haría fallar a asyncpg (503) en vez de dar 409/422.
    generation: int = Field(strict=True, ge=0, le=2**31 - 1)
    # Texto y no `date`: el `date` de pydantic acepta también enteros (marcas de tiempo).
    local_date: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")


class RadioRequestBody(BaseModel):
    model_config = {"extra": "forbid"}

    entry_kind: RadioEntryKind
    entry_id: uuid.UUID


_RADIO_FAILURES: dict[RadioStatus, tuple[int, str, str, str]] = {
    RadioStatus.ENTRY_NOT_FOUND: (404, "No encontrado", "radio.entry_not_found", "No hay radio para esa entrada."),
    RadioStatus.LINK_MISSING: (
        409,
        "Conflicto",
        "conflict.radio_unavailable",
        "Hace falta una cuenta de Last.fm vinculada.",
    ),
    # Sin `Retry-After`: la ventana es deslizante y el cliente no puede esperar un instante concreto.
    RadioStatus.DAILY_CAP_REACHED: (
        429,
        "Demasiadas peticiones",
        "rate_limit.radio_daily",
        "Has creado demasiadas radios nuevas en las últimas 24 horas.",
    ),
}


def radio_failure_response(status: RadioStatus, request_id: str | None) -> JSONResponse:
    status_code, title, code, detail = _RADIO_FAILURES[status]
    return problem_response(
        status_code=status_code, title=title, code=code, detail=detail, request_id=request_id
    )


def radio_rate_limited_response(request_id: str | None, retry_after_s: int) -> JSONResponse:
    response = problem_response(
        status_code=429,
        title="Demasiadas peticiones",
        code="rate_limited",
        detail="Demasiadas radios pedidas. Inténtalo de nuevo en un momento.",
        request_id=request_id,
        retry_after_s=retry_after_s,
    )
    response.headers[RETRY_AFTER_HEADER] = str(retry_after_s)
    return response


def server_today() -> date:
    return datetime.now(UTC).date()


def parse_local_date(raw: str, today: date) -> date | None:
    """La fecha del dispositivo si es válida y está a ±1 día de la del servidor (zonas horarias)."""
    try:
        parsed = date.fromisoformat(raw)
    except ValueError:
        return None
    return parsed if abs((parsed - today).days) <= LOCAL_DATE_TOLERANCE_DAYS else None


def parse_idempotency_key(raw: str | None) -> uuid.UUID | None:
    if raw is None:
        return None
    try:
        return uuid.UUID(raw.strip())
    except ValueError:
        return None


def _invalid_idempotency_key_response(request_id: str | None) -> JSONResponse:
    return problem_response(
        status_code=400,
        title="Solicitud incorrecta",
        code="validation.invalid_idempotency_key",
        detail="Hace falta una cabecera Idempotency-Key con un UUID.",
        request_id=request_id,
    )


def _invalid_local_date_response(request_id: str | None) -> JSONResponse:
    return problem_response(
        status_code=422,
        title="Solicitud no válida",
        code="validation_error",
        detail="El campo local_date no es válido.",
        request_id=request_id,
    )


_SAVE_FAILURES: dict[MixSaveStatus, tuple[int, str, str, str]] = {
    MixSaveStatus.NOT_FOUND: (404, "No encontrado", "mix.not_found", "El mix no existe."),
    MixSaveStatus.KEY_REUSED: (
        409,
        "Conflicto",
        "conflict.idempotency_key_reused",
        "La clave de idempotencia ya se usó con otro mix o generación.",
    ),
    MixSaveStatus.GENERATION_GONE: (
        409,
        "Conflicto",
        "conflict.mix_generation_gone",
        "Esa versión del mix ya no existe.",
    ),
    MixSaveStatus.LIMIT_REACHED: (
        409,
        "Conflicto",
        "playlist.limit_reached",
        "Se alcanzó el máximo permitido.",
    ),
}


def save_failure_response(status: MixSaveStatus, request_id: str | None) -> JSONResponse:
    status_code, title, code, detail = _SAVE_FAILURES[status]
    return problem_response(
        status_code=status_code, title=title, code=code, detail=detail, request_id=request_id
    )


def build_mixes_router(
    engine: AsyncEngine,
    permission_store: PermissionStore,
    write_rate_limiter: RefreshSessionRateLimiter,
    *,
    max_playlists: int = MAX_PLAYLISTS_PER_USER,
    artwork: ArtworkServing | None = None,
    radio_rate_limiter: RefreshSessionRateLimiter | None = None,
    radio_daily_max: int = DEFAULT_RADIO_ON_DEMAND_DAILY_MAX,
) -> APIRouter:
    """`artwork`: sin él las teselas del mix salen vacías y las carátulas de las filas a `null`.

    `write_rate_limiter` es **el mismo** de las escrituras de playlist: guardar un mix cuenta como una.
    `radio_rate_limiter`: el de `POST /me/radios`, aparte (10/min por usuario, m23c §3).
    """
    router = APIRouter()
    if radio_rate_limiter is None:
        radio_rate_limiter = RefreshSessionRateLimiter(limit_per_minute=RADIO_ON_DEMAND_REQUESTS_PER_MINUTE)

    @router.post(
        _PATH + "/{mix_id}/save",
        include_in_schema=False,
        **requires_permission(Permission.PLAYLISTS_MANAGE_OWN),
    )
    async def post_save_mix(
        request: Request,
        mix_id: uuid.UUID,
        body: SaveMixBody,
        idempotency_key: str | None = Header(default=None),
        session: AuthenticatedSession = Depends(require_session),
    ) -> JSONResponse:
        request_id = request_id_of(request)
        allowed, retry_after_s = write_rate_limiter.hit(str(session.user_id))
        if not allowed:
            return rate_limited_response(request_id, retry_after_s)
        key = parse_idempotency_key(idempotency_key)
        if key is None:
            return _invalid_idempotency_key_response(request_id)
        local_date = parse_local_date(body.local_date, server_today())
        if local_date is None:
            return _invalid_local_date_response(request_id)
        try:
            async with engine.begin() as connection:
                outcome = await save_mix_as_playlist(
                    connection,
                    session.user_id,
                    mix_id,
                    body.generation,
                    local_date,
                    key,
                    max_playlists=max_playlists,
                )
            if outcome.playlist is None:
                return save_failure_response(outcome.status, request_id)
            # La escritura ya está confirmada: sin teselas, no un 503 que invite a reintentar.
            request_artwork = None
            if artwork is not None:
                try:
                    request_artwork = await artwork.load(session, playlist_ids=[outcome.playlist.id])
                except (OSError, SQLAlchemyError, DatabaseUnavailableError):
                    logger.warning(
                        "mixes: teselas no disponibles tras guardar (request_id=%s)", request_id
                    )
        except DatabaseUnavailableError as error:
            # Sólo el mensaje: dice qué id cerró un ciclo de fusión.
            logger.error("mixes: %s (request_id=%s)", error, request_id)
            return database_unavailable_response(request_id)
        except (OSError, SQLAlchemyError):
            logger.error("mixes: base de datos no disponible (request_id=%s)", request_id)
            return database_unavailable_response(request_id)
        tiles = (
            [] if request_artwork is None else request_artwork.playlist_tiles_of(outcome.playlist.id)
        )
        return JSONResponse(
            status_code=201 if outcome.status is MixSaveStatus.CREATED else 200,
            content={"playlist": playlist_summary_body(outcome.playlist, tiles)},
            headers={"ETag": f'"{outcome.playlist.revision}"'},
            background=touch_task_of(artwork, request_artwork),
        )

    @router.post("/api/v1/me/radios", include_in_schema=False, **requires_session_only())
    async def post_radio(
        request: Request,
        body: RadioRequestBody,
        session: AuthenticatedSession = Depends(require_session),
    ) -> JSONResponse:
        request_id = request_id_of(request)
        allowed, retry_after_s = radio_rate_limiter.hit(str(session.user_id))
        if not allowed:
            return radio_rate_limited_response(request_id, retry_after_s)
        try:
            async with engine.begin() as connection:
                # M24d §2.6.1: la semilla y `entry_ref` han de ser la pista o el artista vivos, no
                # los absorbidos. `ALBUM` es la tercera clase y no se resuelve: `album` no tiene
                # `merged_into_id`, así que mandar su id por un resolvedor de otra tabla sería
                # incorrecto por intención aunque hoy devolviera el id intacto.
                entry_id = body.entry_id
                if body.entry_kind is RadioEntryKind.TRACK:
                    entry_id = await resolve_live_track_id(connection, entry_id)
                elif body.entry_kind is RadioEntryKind.ARTIST:
                    entry_id = await resolve_live_artist_id(connection, entry_id)
                outcome = await request_radio(
                    connection,
                    session.user_id,
                    body.entry_kind,
                    entry_id,
                    datetime.now(UTC),
                    session_id=session.session_id,
                    daily_max=radio_daily_max,
                )
            if outcome.summary is None:
                return radio_failure_response(outcome.status, request_id)
            request_artwork = (
                await artwork.load(session, mix_ids=[outcome.summary.id])
                if artwork is not None and outcome.summary.item_count > 0
                else None
            )
        except (OSError, SQLAlchemyError, DatabaseUnavailableError) as error:
            # Solo el tipo y el origen del fallo: el mensaje de SQLAlchemy lleva la sentencia y sus parámetros.
            logger.error(
                "mixes: fallo al pedir radio (request_id=%s, error=%s, causa=%s)",
                request_id,
                type(error).__name__,
                type(error.__cause__).__name__ if error.__cause__ is not None else "-",
            )
            return database_unavailable_response(request_id)
        return JSONResponse(
            status_code=200 if outcome.status is RadioStatus.FRESH else 202,
            content={"mix": mix_summary_body(outcome.summary, request_artwork)},
            background=touch_task_of(artwork, request_artwork),
        )

    @router.get(_PATH, include_in_schema=False, **requires_session_only())
    async def get_mixes(
        request: Request, session: AuthenticatedSession = Depends(require_session)
    ) -> JSONResponse:
        request_id = request_id_of(request)
        try:
            async with engine.connect() as connection:
                summaries = await list_mixes(connection, session.user_id)
            request_artwork = (
                await artwork.load(session, mix_ids=[summary.id for summary in summaries])
                if artwork is not None and summaries
                else None
            )
        except (OSError, SQLAlchemyError, DatabaseUnavailableError):
            logger.error("mixes: base de datos no disponible (request_id=%s)", request_id)
            return database_unavailable_response(request_id)
        return JSONResponse(
            status_code=200,
            content={"mixes": [mix_summary_body(summary, request_artwork) for summary in summaries]},
            background=touch_task_of(artwork, request_artwork),
        )

    @router.get(_PATH + "/{mix_id}", include_in_schema=False, **requires_session_only())
    async def get_mix_detail(
        request: Request,
        mix_id: uuid.UUID,
        session: AuthenticatedSession = Depends(require_session),
    ) -> JSONResponse:
        request_id = request_id_of(request)
        try:
            async with engine.connect() as connection:
                found = await get_mix(connection, session.user_id, mix_id)
                if found is None:
                    return _not_found_response(request_id)
                summary, track_ids = found
                unique_ids = list(dict.fromkeys(track_ids))
                metadata = await load_local_track_metadata(connection, unique_ids)
                user_states = await load_user_states(connection, session.user_id, unique_ids)
            async with versioned_read(engine, user_id=session.user_id) as (connection, version):
                projections = await load_track_projections(
                    connection,
                    user_id=session.user_id,
                    track_ids=unique_ids,
                    progress_cache=progress_cache_of(request),
                )
            permissions: frozenset[Permission] = frozenset()
            if metadata:
                permissions = (
                    await permission_store.load(session.user_id, Role(session.role))
                ).permissions
            request_artwork = (
                None
                if artwork is None
                else await artwork.load(session, track_ids=unique_ids, mix_ids=[summary.id])
            )
        except UnknownUserError:
            logger.warning("mixes: la cuenta ya no existe (request_id=%s)", request_id)
            return _session_revoked_response(request_id)
        except (OSError, SQLAlchemyError, DatabaseUnavailableError):
            logger.error("mixes: base de datos no disponible (request_id=%s)", request_id)
            return database_unavailable_response(request_id)
        return JSONResponse(
            status_code=200,
            content={
                "version": version,
                **mix_summary_body(summary, request_artwork),
                "generation": summary.generation,
                "items": _item_rows(
                    summary, track_ids, metadata, projections, permissions, user_states, request_artwork
                ),
            },
            background=touch_task_of(artwork, request_artwork),
        )

    return router
