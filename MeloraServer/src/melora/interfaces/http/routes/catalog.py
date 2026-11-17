"""`GET /api/v1/artists` y `GET /api/v1/artists/{artist_id}` (M6 §4, ADR-0011 §8 y §10.1).
`GET /api/v1/albums/{ref}` ya no vive aquí: lo sirve `routes/albums.py` (vista única).

Los tres son **session-only** (`requires_session_only()`): ADR-0006 §1 no
tiene ningún permiso `catalog.*` en su catálogo congelado de 25, y M6 no
inventa uno paralelo (m6-catalog.md §4). `AuthenticatedSession` solo sirve
aquí para exigir sesión -- ninguna ruta exige un permiso del catálogo para
responder.

Eso no quiere decir que las tres respuestas sean idénticas para cualquier
sesión. Desde M13, el detalle de álbum (hoy `GET /albums/{ref}`, `routes/albums.py`) sí personaliza cada fila en dos
sentidos, cada uno resuelto **una vez por petición, nunca una vez por fila**:
los permisos efectivos del solicitante (`PermissionStore`, igual que
`routes/me.py`), que deciden qué acciones anunciar (D-05: sin
`downloads.request` no aparece `download`); y su propio estado de descarga
(`read_own_track_acquisition_states_on`, con los `track_id`
de todas las pistas del álbum a la vez), que decide si la fila está
`queued`/`downloading`/`failed` en vez de `not_available` para *ese* usuario
(ADR-0011 §10.2, pasos 3 y 4; D-83: nunca por el job de otro). `list_artists`
y `get_artist` no llevan filas con acciones ni con estado de descarga y no
pagan ninguna de las dos consultas.

Traduce HTTP puro: parseo de query/ruta, mapeo de `CatalogStore` (lecturas
de dominio) y `track_row.py` (proyección por fila) a la forma exacta de
ADR-0011, y los cuatro errores de dominio a `problem+json`. Ninguna lógica
de disponibilidad ni de acciones vive aquí -- ambas ya llegan resueltas de
`catalog/availability.py` y de `track_row.py`.
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime
from typing import Annotated, NamedTuple
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine
from starlette.background import BackgroundTask

from melora.acquisition.bulk_store import find_own_live_items_by_track
from melora.acquisition.own_pause import read_is_paused
from melora.acquisition.service import (
    OwnTrackAcquisitionStates,
    read_own_track_acquisition_states_on,
)
from melora.catalog.artist_identity import browse_ids_of_artists, resolve_live_artist_id
from melora.catalog.queries import (
    AlbumDetail,
    AlbumSummary,
    AlbumTrack,
    ArtistDetail,
    ArtistSummary,
    CatalogStore,
    DEFAULT_LIMIT,
    InvalidCursorError,
    UnknownAlbumError,
    UnknownArtistError,
)
from melora.data.versioned_read import versioned_read
from melora.identity.permission_store import (
    EffectivePermissions,
    PermissionStore,
    UnknownUserError,
)
from melora.identity.permissions import Permission, Role
from melora.identity.session_validation import AuthenticatedSession
from melora.interfaces.http.artist_on_server import load_artist_on_server
from melora.interfaces.http.artwork_serving import ArtworkServing, RequestArtwork, touch_task_of
from melora.interfaces.http.authentication import require_session
from melora.interfaces.http.capability import requires_session_only
from melora.interfaces.http.catalog_rows import load_catalog_row_inputs, on_server_track_rows
from melora.interfaces.http.follow_identity import followed_at_of_identity
from melora.interfaces.http.list_bulk import ListBulkInfo, album_source, load_list_bulk_info
from melora.interfaces.http.local_track_search import strongest_own_item_phase
from melora.interfaces.http.problem_json import problem_response
from melora.interfaces.http.progress_cache_access import progress_cache_of
from melora.interfaces.http.rate_limit import RETRY_AFTER_HEADER
from melora.interfaces.http.track_row import (
    SERVED_ACTIONS,
    RowAvailabilityInputs,
    available_actions,
    can_reprioritize_own,
    derive_row_availability,
    download_summary,
    own_job_phase,
    track_list_item_body,
    track_object_body,
)
from melora.library.like_store import load_user_states
from melora.library.models import TrackUserState
from melora.library.saved_album_store import saved_at_of_album
from melora.matching.store import find_pending_track_ids
from melora.platform.errors import DatabaseUnavailableError
from melora.platform.timestamps import format_contract_timestamp

logger = logging.getLogger(__name__)

# Igual que en `routes/me.py` y `routes/sessions.py`: no es parte del
# contrato, es el margen que esta implementación da tras un fallo de base de
# datos, y las tres rutas comparten el mismo valor que el resto del servidor.
_DATABASE_UNAVAILABLE_RETRY_AFTER_SECONDS = 5

# M13: `SERVED_ACTIONS` ya no está vacío (`"download"`, `"cancel_own_request"`),
# así que el segundo candado de `available_actions()` -- los permisos reales
# del solicitante -- ya puede decidir algo, y hay que resolverlo de verdad
# (`PermissionStore`, como hace `routes/me.py`). Lo que M6 decidió aquí sigue
# en pie: **una consulta por petición, no una por fila**. Un álbum tiene N
# pistas y cada una pasa por `_track_list_item_body`; cargar los permisos ahí
# dentro repetiría la misma consulta N veces para la misma sesión. Por eso se
# resuelve una sola vez en el endpoint (`get_album`) y se pasa hacia abajo
# como parámetro explícito -- nunca se relee desde dentro de la fila.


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


def _not_found_response(request_id: str | None, detail: str) -> JSONResponse:
    # Mismo `code` que `routes/sessions.py:_not_found_response` (ADR-0011
    # §2): un catálogo con id inexistente y una sesión con id inexistente son
    # el mismo tipo de error de contrato, y no hace falta un segundo nombre.
    return problem_response(
        status_code=404,
        title="No encontrado",
        code="not_found",
        detail=detail,
        request_id=request_id,
    )


def _invalid_cursor_response(request_id: str | None) -> JSONResponse:
    # Un cursor manipulado es entrada del cliente, no un fallo del servidor
    # (ADR-0011 §3): `400`, nunca `500` ni un escaneo completo silencioso.
    return problem_response(
        status_code=400,
        title="Solicitud incorrecta",
        code="validation.invalid_cursor",
        detail="El cursor de paginación no es válido.",
        request_id=request_id,
    )


def _format_date(value: date | None) -> str | None:
    return value.isoformat() if value is not None else None


class ListArtistsQuery(BaseModel):
    """Parámetros de `GET /api/v1/artists` (ADR-0011 §3).

    Sin `le=` en `limit` a propósito: el tope de 200 ya lo aplica
    `catalog/queries.py:_clamp_limit`, en el dominio. Repetirlo aquí -- con
    el mismo número o, peor, con uno distinto por descuido -- es la clase de
    divergencia que una sola fuente de verdad evita.
    """

    limit: int = Field(default=DEFAULT_LIMIT, ge=1)
    cursor: str | None = None


def artist_summary_body(
    artist: ArtistSummary, artwork: dict[str, object] | None = None
) -> dict[str, object]:
    # `artwork` es el objeto de M27 §2.1 ya firmado para el solicitante, o `None`
    # (sin carátula, o quien llama aún no resuelve carátulas: páginas externas, S9a).
    return {
        "id": str(artist.id),
        "name": artist.name,
        "disambiguation": artist.disambiguation,
        "artwork": artwork,
    }


def album_summary_body(
    album: AlbumSummary, artwork: dict[str, object] | None = None
) -> dict[str, object]:
    return {
        "id": str(album.id),
        "title": album.title,
        "release_date": _format_date(album.release_date),
        "release_type": album.release_type,
        "edition": album.edition,
        "total_tracks": album.total_tracks,
        "artwork": artwork,
    }


def _album_summaries(
    albums: Sequence[AlbumSummary], artwork: RequestArtwork | None
) -> list[dict[str, object]]:
    return [
        album_summary_body(album, None if artwork is None else artwork.album_artwork(album.id))
        for album in albums
    ]


def _artist_detail_body(
    detail: ArtistDetail,
    *,
    permissions: frozenset[Permission],
    followed_at: datetime | None,
    youtube_music_browse_id: str | None,
    on_your_server: dict[str, object],
    artwork: RequestArtwork | None = None,
    redirected_from: UUID | None = None,
) -> dict[str, object]:
    body: dict[str, object] = {
        "id": str(detail.id),
        "name": detail.name,
        "disambiguation": detail.disambiguation,
        "artwork": None if artwork is None else artwork.artist_artwork(detail.id),
        # M10 v2 S2: el canal de YouTube Music del artista, o `null` si no tiene.
        "youtube_music_browse_id": youtube_music_browse_id,
        "albums": _album_summaries(detail.albums, artwork),
        # M10 v2 S4b: lo mismo que la sección de la página externa del artista.
        "on_your_server": on_your_server,
        # M10 §2.2.5: una sola acción para las dos direcciones; el sentido lo
        # decide `user_state.is_followed`.
        "user_state": {
            "is_followed": followed_at is not None,
            "followed_at": (
                format_contract_timestamp(followed_at) if followed_at is not None else None
            ),
        },
        "available_actions": (
            ["follow_artist"] if Permission.LIBRARY_MANAGE_OWN in permissions else []
        ),
    }
    # M24d §2.6: la clave sólo aparece si hubo redirección (200, no 301).
    if redirected_from is not None:
        body["redirected_from"] = str(redirected_from)
    return body


def _track_object_body(
    track: AlbumTrack, album: AlbumDetail, artwork: RequestArtwork | None
) -> dict[str, object]:
    return track_object_body(
        artwork_refs=None if artwork is None else artwork.tracks.get(track.id),
        signer=None if artwork is None else artwork.signer,
        track_id=track.id,
        title=track.title,
        artists=[
            {
                "artist_id": str(artist.artist_id),
                "name": artist.name,
                "role": artist.role,
                "position": artist.position,
            }
            for artist in track.artists
        ],
        album_id=album.id,
        album_title=album.title,
        duration_ms=track.duration_ms,
        variant={
            "version_type": track.variant.version_type,
            "explicitness": track.variant.explicitness,
            "version_label": track.variant.version_label,
            "remaster_year": track.variant.remaster_year,
            "is_official_audio": track.variant.is_official_audio,
        },
        variant_key=track.variant_key,
        shared_availability=track.availability,
    )


class _BuiltRow(NamedTuple):
    """Una fila ya construida **y** la disponibilidad con la que se construyó.

    Las dos salen juntas de `_track_list_item_body` a propósito. La versión
    anterior devolvía solo el cuerpo, así que `_album_detail_body` volvía a
    derivar la disponibilidad de cada pista en un segundo bloque para poder
    contar el resumen. Los dos literales eran idénticos y el resultado era
    correcto, pero ADR-0011 §10.5 define el resumen como la agregación de las
    filas **tal como las ve ese usuario**, y el docstring de `download_summary`
    se apoya en que no tiene otra fuente que la fila.

    Con dos sitios de construcción sí la tenía. El día que M13 rellene
    `own_active_job_phase` donde se construye la fila -- que es el sitio obvio
    -- y se deje el segundo bloque, las filas dirían `downloading` mientras el
    contador dijera `0`, y la garantía de punto único sobre la que descansa
    D-83 desaparecería sin que nada fallara. Una derivación por fila, y el
    resumen no puede discrepar porque no tiene de dónde.
    """

    body: dict[str, object]
    availability: RowAvailability


def _track_list_item_body(
    track: AlbumTrack,
    album: AlbumDetail,
    *,
    position: int,
    permissions: frozenset[Permission],
    own_acquisition_states: OwnTrackAcquisitionStates,
    pending_pick_track_ids: frozenset[UUID],
    own_batch_items: dict[UUID, list[tuple[str, str | None]]],
    user_state: TrackUserState,
    user_is_paused: bool,
    artwork: RequestArtwork | None = None,
) -> _BuiltRow:
    own_active_job_phase = own_job_phase(own_acquisition_states.active_job_state_for(track.id))
    own_batch_item_phase = strongest_own_item_phase(own_batch_items.get(track.id, []))
    row_inputs = RowAvailabilityInputs(
        shared_availability=track.availability,
        # Mismas fuentes que `load_track_projections` (pick de identidad abierto e
        # item de lote propios, M14 S7a), cargadas una vez por petición.
        has_own_pending_pick=track.id in pending_pick_track_ids,
        own_active_job_phase=own_active_job_phase,
        own_last_attempt_failed=own_acquisition_states.previous_attempt_failed_for(
            track.id
        ),
        own_batch_item_phase=own_batch_item_phase,
    )
    row_availability = derive_row_availability(row_inputs)
    actions = available_actions(
        row_availability,
        permissions=permissions,
        served_actions=SERVED_ACTIONS,
        has_own_active_job=own_active_job_phase is not None,
        can_reprioritize_own=can_reprioritize_own(
            row_availability,
            own_active_job_phase=own_active_job_phase,
            own_job_is_rotatable=own_acquisition_states.is_rotatable(track.id),
            own_batch_item_phase=own_batch_item_phase,
            user_is_paused=user_is_paused,
        ),
    )
    body = track_list_item_body(
        # ADR-0011 §10.1 dice literalmente "posición estable, **no el
        # track_id**", y se respeta al pie de la letra aunque en un álbum el
        # id de la pista serviría: `album_track` no tiene clave sustituta y
        # una grabación aparece a lo sumo una vez por álbum.
        #
        # El motivo de la regla se ve en M9. Playlist, mix y liked songs
        # comparten este mismo tipo de fila, y una playlist **sí** puede
        # contener dos veces la misma pista. Si M6 publicara
        # `item_id == track_id`, cualquier cliente que use `item_id` como
        # clave de fila -- o para deduplicar -- funcionaría durante tres
        # milestones y se rompería en silencio el día que apareciera la
        # primera playlist con un duplicado. La posición dentro del álbum es
        # estable, es la identidad de la fila, y no es el id de nada más.
        item_id=f"{track.disc_no}-{track.track_no}",
        position=position,
        track=_track_object_body(track, album, artwork),
        row_availability=row_availability,
        playable_asset=track.playable_asset,
        actions=actions,
        user_state=user_state,
        download_progress=own_acquisition_states.progress_for(track.id),
        has_own_active_job=own_active_job_phase is not None,
    )
    return _BuiltRow(body=body, availability=row_availability)


def _album_detail_body(
    detail: AlbumDetail,
    *,
    permissions: frozenset[Permission],
    own_acquisition_states: OwnTrackAcquisitionStates,
    pending_pick_track_ids: frozenset[UUID],
    own_batch_items: dict[UUID, list[tuple[str, str | None]]],
    bulk_info: ListBulkInfo,
    user_states: dict[UUID, TrackUserState],
    saved_at: datetime | None,
    user_is_paused: bool,
    artwork: RequestArtwork | None = None,
) -> dict[str, object]:
    rows = [
        _track_list_item_body(
            track,
            detail,
            position=position,
            permissions=permissions,
            own_acquisition_states=own_acquisition_states,
            pending_pick_track_ids=pending_pick_track_ids,
            own_batch_items=own_batch_items,
            # Indexado, no `.get`: `load_user_states` devuelve toda pista pedida,
            # y una que falte es un fallo que debe verse, no un `false` mudo.
            user_state=user_states[track.id],
            user_is_paused=user_is_paused,
            artwork=artwork,
        )
        for position, track in enumerate(detail.tracks, start=1)
    ]
    return {
        "id": str(detail.id),
        "title": detail.title,
        "primary_artist_id": str(detail.primary_artist_id),
        "primary_artist_name": detail.primary_artist_name,
        "release_date": _format_date(detail.release_date),
        "release_type": detail.release_type,
        "edition": detail.edition,
        "total_tracks": detail.total_tracks,
        "artwork": None if artwork is None else artwork.album_artwork(detail.id),
        # M10 §2.2.5: una sola acción para las dos direcciones; el sentido lo
        # decide `user_state.is_saved`.
        "user_state": {
            "is_saved": saved_at is not None,
            "saved_at": format_contract_timestamp(saved_at) if saved_at is not None else None,
        },
        "available_actions": (
            ["save_album"] if Permission.LIBRARY_MANAGE_OWN in permissions else []
        ),
        "items": [row.body for row in rows],
        "track_list": {
            "kind": "album",
            "id": str(detail.id),
            "supports_bulk_download": True,
            "revision": None,
        },
        "active_bulk": bulk_info.active_bulk,
        "download_summary": download_summary(
            [row.availability for row in rows],
            cancelled=bulk_info.count_cancelled(
                (track.id, None, row.availability)
                for track, row in zip(detail.tracks, rows, strict=True)
            ),
        ),
    }


async def _load_effective_permissions(
    permission_store: PermissionStore,
    session: AuthenticatedSession,
    request_id: str | None,
    *,
    operation: str,
) -> EffectivePermissions | JSONResponse:
    """Permisos del solicitante, o la respuesta de error que corresponde."""
    try:
        return await permission_store.load(session.user_id, Role(session.role))
    except UnknownUserError:
        # La cuenta desapareció entre validar la sesión y leer sus permisos --
        # la misma ventana de carrera que documenta `routes/me.py`. El recurso
        # es catálogo compartido, así que cabría servir la página con permisos
        # vacíos; se descarta: la sesión ya pasó `require_session`, y lo que
        # falló es resolver *quién* la tiene detrás, un problema de identidad
        # y no de este recurso. Tratarla como válida dejaría a un cliente
        # viendo 200 en el catálogo y 401 en `/me/bootstrap` para la misma
        # sesión muerta. Mismo código que `me.py`.
        logger.warning(
            "%s: la cuenta ya no existe (request_id=%s)", operation, request_id
        )
        return problem_response(
            status_code=401,
            title="No autenticado",
            code="auth.session_revoked",
            detail="La sesión ha terminado.",
            request_id=request_id,
        )
    except DatabaseUnavailableError:
        logger.error(
            "%s: base de datos no disponible al leer permisos (request_id=%s)",
            operation,
            request_id,
        )
        return _database_unavailable_response(request_id)


@dataclass(frozen=True, slots=True)
class CatalogAlbumPage:
    """Un álbum sólo del servidor, con la forma antigua de `GET /albums/{id}` (sin `browse_id`)."""

    content: dict[str, object]
    background: BackgroundTask | None


async def serve_catalog_album(
    catalog_store: CatalogStore,
    permission_store: PermissionStore,
    engine: AsyncEngine,
    artwork: ArtworkServing | None,
    request: Request,
    session: AuthenticatedSession,
    album_id: UUID,
) -> CatalogAlbumPage | JSONResponse:
    """Lectura del álbum del catálogo para el solicitante; 404 `album.not_found` si no existe."""
    request_id = _request_id(request)
    try:
        detail = await catalog_store.get_album_with_tracks(album_id)
    except UnknownAlbumError:
        return problem_response(
            status_code=404,
            title="No encontrado",
            code="album.not_found",
            detail="No existe un álbum con ese identificador.",
            request_id=request_id,
        )
    except DatabaseUnavailableError:
        logger.error(
            "catalog.album.get: base de datos no disponible (request_id=%s)",
            request_id,
        )
        return _database_unavailable_response(request_id)

    # Una sola consulta de permisos por petición, después de confirmar
    # que el álbum existe (no tiene sentido pagarla para un 404) y antes
    # de construir ninguna fila: `_track_list_item_body` recibe el
    # resultado ya resuelto y no vuelve a preguntar, aunque el álbum
    # tenga N pistas.
    effective = await _load_effective_permissions(
        permission_store, session, request_id, operation="catalog.album.get"
    )
    if isinstance(effective, JSONResponse):
        return effective

    # El estado del solicitante (like, en biblioteca) de todas las pistas del
    # álbum, en una sola consulta por página y no una por fila; y si el álbum
    # mismo está guardado, en la misma conexión.
    album_track_ids = [track.id for track in detail.tracks]
    try:
        async with engine.connect() as connection:
            user_states = await load_user_states(connection, session.user_id, album_track_ids)
            saved_at = await saved_at_of_album(connection, session.user_id, album_id)
        # Todo lo que decide la disponibilidad de las filas, con la versión
        # de «mis descargas», en una transacción nueva (spec m19 §1.2,
        # ADR-0027 §4). Una sola consulta por lote (pasos 3 y 4 de
        # ADR-0011 §10.2) con los `track_id` de **todas** las pistas del
        # álbum, no una por fila; sin ella el servidor olvidaba la descarga
        # propia en cuanto el cliente volvía a pedir el álbum.
        async with versioned_read(engine, user_id=session.user_id) as (
            versioned_connection,
            version,
        ):
            own_acquisition_states = await read_own_track_acquisition_states_on(
                versioned_connection,
                user_id=session.user_id,
                track_ids=album_track_ids,
                progress_cache=progress_cache_of(request),
            )
            # M14: pick de identidad e items de lote propios de las pistas del
            # álbum, y el lote del usuario sobre este álbum.
            pending_pick_track_ids = await find_pending_track_ids(
                versioned_connection, user_id=session.user_id, track_ids=album_track_ids
            )
            own_batch_items = await find_own_live_items_by_track(
                versioned_connection, user_id=session.user_id, track_ids=album_track_ids
            )
            user_is_paused = bool(
                await read_is_paused(versioned_connection, user_id=session.user_id)
            )
            bulk_info = await load_list_bulk_info(
                versioned_connection, user_id=session.user_id, source=album_source(album_id)
            )
    except (OSError, SQLAlchemyError):
        logger.error(
            "catalog.album.get: base de datos no disponible al leer "
            "el estado de biblioteca (request_id=%s)",
            request_id,
        )
        return _database_unavailable_response(request_id)

    try:
        # Álbum fijado: `track.album` de cada fila es **este** álbum, no el más antiguo.
        request_artwork = (
            None
            if artwork is None
            else await artwork.load(
                session,
                track_ids=album_track_ids,
                album_ids=[album_id],
                pinned_album_id=album_id,
            )
        )
    except DatabaseUnavailableError:
        logger.error("catalog.album.get: carátulas no disponibles (request_id=%s)", request_id)
        return _database_unavailable_response(request_id)

    return CatalogAlbumPage(
        background=touch_task_of(artwork, request_artwork),
        content={
            "version": version,
            **_album_detail_body(
                detail,
                permissions=effective.permissions,
                own_acquisition_states=own_acquisition_states,
                pending_pick_track_ids=pending_pick_track_ids,
                own_batch_items=own_batch_items,
                bulk_info=bulk_info,
                user_states=user_states,
                saved_at=saved_at,
                user_is_paused=user_is_paused,
                artwork=request_artwork,
            ),
        },
    )


def build_catalog_router(
    catalog_store: CatalogStore,
    permission_store: PermissionStore,
    engine: AsyncEngine,
    *,
    artwork: ArtworkServing | None = None,
) -> APIRouter:
    """`artwork` (M27 S8b): sin él las carátulas siguen saliendo a `null`."""
    router = APIRouter()

    async def load_artwork(
        session: AuthenticatedSession,
        *,
        track_ids: Sequence[UUID] = (),
        album_ids: Sequence[UUID] = (),
        artist_ids: Sequence[UUID] = (),
        pinned_album_id: UUID | None = None,
    ) -> RequestArtwork | None:
        if artwork is None:
            return None
        return await artwork.load(
            session,
            track_ids=track_ids,
            album_ids=album_ids,
            artist_ids=artist_ids,
            pinned_album_id=pinned_album_id,
        )

    @router.get(
        "/api/v1/artists",
        include_in_schema=False,
        **requires_session_only(),
    )
    async def list_artists(
        request: Request,
        params: Annotated[ListArtistsQuery, Query()],
        session: AuthenticatedSession = Depends(require_session),
    ) -> JSONResponse:
        request_id = _request_id(request)
        try:
            page = await catalog_store.list_artists(limit=params.limit, cursor=params.cursor)
        except InvalidCursorError:
            return _invalid_cursor_response(request_id)
        except DatabaseUnavailableError:
            logger.error(
                "catalog.artists.list: base de datos no disponible (request_id=%s)",
                request_id,
            )
            return _database_unavailable_response(request_id)

        try:
            request_artwork = await load_artwork(
                session, artist_ids=[artist.id for artist in page.items]
            )
        except DatabaseUnavailableError:
            logger.error(
                "catalog.artists.list: carátulas no disponibles (request_id=%s)", request_id
            )
            return _database_unavailable_response(request_id)

        return JSONResponse(
            status_code=200,
            content={
                "items": [
                    artist_summary_body(
                        artist,
                        None if request_artwork is None else request_artwork.artist_artwork(artist.id),
                    )
                    for artist in page.items
                ],
                "next_cursor": page.next_cursor,
            },
            background=touch_task_of(artwork, request_artwork),
        )

    @router.get(
        "/api/v1/artists/{artist_id}",
        include_in_schema=False,
        **requires_session_only(),
    )
    async def get_artist(
        artist_id: UUID,
        request: Request,
        session: AuthenticatedSession = Depends(require_session),
    ) -> JSONResponse:
        request_id = _request_id(request)
        # M24d-2 S10a: se resuelve una sola vez, arriba, y `artist_id` pasa a ser el
        # vivo para todo lo que sigue; si un sitio usara el pedido, la respuesta
        # mezclaría datos del artista fusionado y del superviviente.
        requested_artist_id = artist_id
        try:
            async with engine.connect() as connection:
                artist_id = await resolve_live_artist_id(connection, requested_artist_id)
        except DatabaseUnavailableError as error:
            # El mensaje del resolver dice qué id cerró un ciclo: sin él un dato corrupto
            # se confunde con una caída de la base. Sólo el mensaje, no `exc_info`.
            logger.error(
                "catalog.artist.get: no se pudo resolver el artista vivo: %s (request_id=%s)",
                error,
                request_id,
            )
            return _database_unavailable_response(request_id)
        except (OSError, SQLAlchemyError):
            logger.error(
                "catalog.artist.get: base de datos no disponible al resolver el artista "
                "vivo (request_id=%s)",
                request_id,
            )
            return _database_unavailable_response(request_id)
        redirected_from = requested_artist_id if artist_id != requested_artist_id else None
        try:
            detail = await catalog_store.get_artist_with_albums(artist_id)
        except UnknownArtistError:
            return _not_found_response(
                request_id, "No existe un artista con ese identificador."
            )
        except DatabaseUnavailableError:
            logger.error(
                "catalog.artist.get: base de datos no disponible (request_id=%s)",
                request_id,
            )
            return _database_unavailable_response(request_id)

        effective = await _load_effective_permissions(
            permission_store, session, request_id, operation="catalog.artist.get"
        )
        if isinstance(effective, JSONResponse):
            return effective

        try:
            async with engine.connect() as connection:
                followed_at = await followed_at_of_identity(
                    connection, session.user_id, artist_id
                )
                browse_ids = await browse_ids_of_artists(connection, [artist_id])
                found = await load_artist_on_server(
                    connection, user_id=session.user_id, artist_ids=[artist_id]
                )
                row_inputs = await load_catalog_row_inputs(
                    connection, session, found.track_ids, progress_cache_of(request)
                )
        except (OSError, SQLAlchemyError):
            logger.error(
                "catalog.artist.get: base de datos no disponible al leer "
                "si lo sigue (request_id=%s)",
                request_id,
            )
            return _database_unavailable_response(request_id)

        try:
            request_artwork = await load_artwork(
                session,
                track_ids=found.track_ids,
                album_ids=[album.id for album in [*detail.albums, *found.albums]],
                artist_ids=[artist_id],
            )
        except DatabaseUnavailableError:
            logger.error("catalog.artist.get: carátulas no disponibles (request_id=%s)", request_id)
            return _database_unavailable_response(request_id)

        return JSONResponse(
            status_code=200,
            content=_artist_detail_body(
                detail,
                permissions=effective.permissions,
                followed_at=followed_at,
                youtube_music_browse_id=browse_ids.get(artist_id),
                on_your_server={
                    "tracks": on_server_track_rows(
                        found,
                        row_inputs,
                        effective.permissions,
                        item_id_prefix="artist-on-server",
                        artwork=request_artwork,
                    ),
                    "albums": _album_summaries(found.albums, request_artwork),
                    "total_tracks": found.total_tracks,
                },
                artwork=request_artwork,
                redirected_from=redirected_from,
            ),
            background=touch_task_of(artwork, request_artwork),
        )

    return router
