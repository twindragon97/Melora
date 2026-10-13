"""`GET /api/v1/artists`, `GET /api/v1/artists/{artist_id}`, `GET
/api/v1/albums/{album_id}` (M6 §4, ADR-0011 §8 y §10.1).

Los tres son **session-only** (`requires_session_only()`): ADR-0006 §1 no
tiene ningún permiso `catalog.*` en su catálogo congelado de 25, y M6 no
inventa uno paralelo (m6-catalog.md §4). `AuthenticatedSession` solo sirve
aquí para exigir sesión -- ninguna ruta exige un permiso del catálogo para
responder.

Eso no quiere decir que las tres respuestas sean idénticas para cualquier
sesión. Desde M13, `GET /albums/{album_id}` sí personaliza cada fila en dos
sentidos, cada uno resuelto **una vez por petición, nunca una vez por fila**:
los permisos efectivos del solicitante (`PermissionStore`, igual que
`routes/me.py`), que deciden qué acciones anunciar (D-05: sin
`downloads.request` no aparece `download`); y su propio estado de descarga
(`AcquisitionService.read_own_track_acquisition_states`, con los `track_id`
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
from datetime import date
from typing import Annotated, NamedTuple
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from melora.acquisition.models import JobState
from melora.acquisition.service import AcquisitionService, OwnTrackAcquisitionStates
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
from melora.identity.permission_store import PermissionStore, UnknownUserError
from melora.identity.permissions import Permission, Role
from melora.identity.session_validation import AuthenticatedSession
from melora.interfaces.http.authentication import require_session
from melora.interfaces.http.capability import requires_session_only
from melora.interfaces.http.problem_json import problem_response
from melora.interfaces.http.rate_limit import RETRY_AFTER_HEADER
from melora.interfaces.http.track_row import (
    SERVED_ACTIONS,
    OwnJobPhase,
    RowAvailabilityInputs,
    audio_reference,
    available_actions,
    derive_row_availability,
    download_summary,
)
from melora.platform.errors import DatabaseUnavailableError

logger = logging.getLogger(__name__)

# Paso 3 de la escalera (ADR-0011 §10.2): a qué `OwnJobPhase` se proyecta cada
# `JobState` **no terminal** de un job con solicitante propio vivo. Los
# valores coinciden a propósito con los de `OwnJobPhase` -- ver su docstring
# en `track_row.py` sobre por qué `requested`/`resolving` son `matching`,
# `queued`/`paused` son `queued` y `downloading`/`validating` son
# `downloading`. `awaiting_pick` queda sin entrada: en M13 ningún camino lo
# produce (D-70, una sola fuente), y `.get()` devolviendo `None` para un
# estado inalcanzable es más honesto que inventarle una fase.
_OWN_JOB_PHASE_BY_STATE: dict[JobState, OwnJobPhase] = {
    JobState.REQUESTED: OwnJobPhase.MATCHING,
    JobState.RESOLVING: OwnJobPhase.MATCHING,
    JobState.QUEUED: OwnJobPhase.QUEUED,
    JobState.PAUSED: OwnJobPhase.QUEUED,
    JobState.DOWNLOADING: OwnJobPhase.DOWNLOADING,
    JobState.VALIDATING: OwnJobPhase.DOWNLOADING,
}


def _own_job_phase(state: JobState | None) -> OwnJobPhase | None:
    """`None` si no hay job activo propio, o si su estado no se traduce (ver
    `_OWN_JOB_PHASE_BY_STATE`) -- los dos casos son "ninguna fase" para la
    escalera de `track_row.py`.
    """
    if state is None:
        return None
    return _OWN_JOB_PHASE_BY_STATE.get(state)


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


def _artist_summary_body(artist: ArtistSummary) -> dict[str, object]:
    return {
        "id": str(artist.id),
        "name": artist.name,
        "disambiguation": artist.disambiguation,
        # Igual que `_album_summary_body` y `track.album.artwork`: sin tabla de
        # carátulas en M6 (D-98) el campo viaja vacío, pero **existe**. Faltaba
        # solo aquí, y esa asimetría es la que hace que un cliente escriba dos
        # rutas de lectura distintas para el mismo concepto y que una de las
        # dos se olvide el día que las imágenes lleguen de verdad.
        "artwork": None,
    }


def _album_summary_body(album: AlbumSummary) -> dict[str, object]:
    return {
        "id": str(album.id),
        "title": album.title,
        "release_date": _format_date(album.release_date),
        "release_type": album.release_type,
        "edition": album.edition,
        "total_tracks": album.total_tracks,
        # Sin tabla de carátulas en M6 (D-98): el campo existe y viaja
        # honestamente vacío, igual que en `track.album.artwork` (§8).
        "artwork": None,
    }


def _artist_detail_body(detail: ArtistDetail) -> dict[str, object]:
    return {
        "id": str(detail.id),
        "name": detail.name,
        "disambiguation": detail.disambiguation,
        "albums": [_album_summary_body(album) for album in detail.albums],
    }


def _track_object_body(track: AlbumTrack, album: AlbumDetail) -> dict[str, object]:
    """El recurso `track` compartido de ADR-0011 §8, idéntico para cualquier
    usuario que lo pida -- nada de este cuerpo depende del solicitante.
    """
    return {
        "id": str(track.id),
        "title": track.title,
        "artists": [
            {
                "artist_id": str(artist.artist_id),
                "name": artist.name,
                "role": artist.role,
                "position": artist.position,
            }
            for artist in track.artists
        ],
        "album": {
            "album_id": str(album.id),
            "title": album.title,
            "artwork": None,
        },
        "duration_ms": track.duration_ms,
        # ADR-0001 §5 R1: siempre `NULL` en v1, ningún productor todavía.
        "isrc": None,
        "variant": {
            "version_type": track.variant.version_type,
            "explicitness": track.variant.explicitness,
            "version_label": track.variant.version_label,
            "remaster_year": track.variant.remaster_year,
            "is_official_audio": track.variant.is_official_audio,
        },
        "variant_key": track.variant_key,
        "availability": track.availability.value,
        "artwork": None,
    }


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
) -> _BuiltRow:
    row_inputs = RowAvailabilityInputs(
        shared_availability=track.availability,
        # `has_own_pending_pick` queda fijo en `False`: es del subsistema de
        # matching (M11/M12, pick de identidad), no del de adquisición (M13),
        # y no tiene fuente todavía en esta ruta -- mezclarlo aquí duplicaría
        # trabajo de otro milestone en vez de resolver el suyo. Ver el
        # informe de este arreglo.
        has_own_pending_pick=False,
        own_active_job_phase=_own_job_phase(
            own_acquisition_states.active_job_state_for(track.id)
        ),
        own_last_attempt_failed=own_acquisition_states.previous_attempt_failed_for(
            track.id
        ),
    )
    row_availability = derive_row_availability(row_inputs)
    actions = available_actions(
        row_availability, permissions=permissions, served_actions=SERVED_ACTIONS
    )
    body: dict[str, object] = {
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
        "item_id": f"{track.disc_no}-{track.track_no}",
        "position": position,
        "track": _track_object_body(track, album),
        # Sin biblioteca privada en M6 (D-03, m6-catalog.md §4): nada está
        # en ella todavía, para nadie.
        "user_state": {"is_liked": False, "in_library": False, "added_at": None},
        "availability": row_availability.value,
        "audio": audio_reference(track.playable_asset),
        "playback_state": "idle",
        "download_progress": None,
        "pick_ref": None,
        "failure": None,
        "available_actions": list(actions),
    }
    return _BuiltRow(body=body, availability=row_availability)


def _album_detail_body(
    detail: AlbumDetail,
    *,
    permissions: frozenset[Permission],
    own_acquisition_states: OwnTrackAcquisitionStates,
) -> dict[str, object]:
    rows = [
        _track_list_item_body(
            track,
            detail,
            position=position,
            permissions=permissions,
            own_acquisition_states=own_acquisition_states,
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
        "artwork": None,
        "items": [row.body for row in rows],
        "track_list": {
            "kind": "album",
            "id": str(detail.id),
            # M14 (§10.8 ADR-0011): la descarga masiva no existe todavía.
            "supports_bulk_download": False,
            "revision": None,
        },
        "download_summary": download_summary([row.availability for row in rows]),
    }


def build_catalog_router(
    catalog_store: CatalogStore,
    permission_store: PermissionStore,
    acquisition_service: AcquisitionService,
) -> APIRouter:
    router = APIRouter()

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

        return JSONResponse(
            status_code=200,
            content={
                "items": [_artist_summary_body(artist) for artist in page.items],
                "next_cursor": page.next_cursor,
            },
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

        return JSONResponse(status_code=200, content=_artist_detail_body(detail))

    @router.get(
        "/api/v1/albums/{album_id}",
        include_in_schema=False,
        **requires_session_only(),
    )
    async def get_album(
        album_id: UUID,
        request: Request,
        session: AuthenticatedSession = Depends(require_session),
    ) -> JSONResponse:
        request_id = _request_id(request)
        try:
            detail = await catalog_store.get_album_with_tracks(album_id)
        except UnknownAlbumError:
            return _not_found_response(
                request_id, "No existe un álbum con ese identificador."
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
        try:
            effective = await permission_store.load(
                session.user_id, Role(session.role)
            )
        except UnknownUserError:
            # La cuenta desapareció entre validar la sesión y leer sus
            # permisos -- la misma ventana de carrera que documenta
            # `routes/me.py`. La diferencia es que aquí el recurso es
            # catálogo compartido, no el perfil del solicitante, así que cabría
            # pensar en servir la página igualmente (con permisos vacíos, sin
            # acciones) ya que los datos no son suyos. Se descarta: la sesión
            # ya pasó `require_session`, así que lo único que falló es
            # resolver *quién* la tiene detrás, y eso es un problema de
            # identidad, no de este recurso -- una sesión que ya no
            # corresponde a ninguna cuenta no es válida para pedir nada,
            # catálogo incluido. Tratarla aquí como válida (aunque fuese con
            # cero permisos) dejaría a un cliente viendo 200 en `/albums/*` y
            # 401 en `/me/bootstrap` para la misma sesión muerta, una
            # inconsistencia que solo retrasa que el cliente reaccione y
            # vuelva a autenticarse. Mismo código que `me.py`.
            logger.warning(
                "catalog.album.get: la cuenta ya no existe (request_id=%s)",
                request_id,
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
                "catalog.album.get: base de datos no disponible al leer "
                "permisos (request_id=%s)",
                request_id,
            )
            return _database_unavailable_response(request_id)

        # Misma regla que los permisos, justo arriba: una sola consulta por
        # lote (pasos 3 y 4 de ADR-0011 §10.2) con los `track_id` de **todas**
        # las pistas del álbum, no una por fila. Sin esto, el servidor
        # olvidaba la descarga propia en cuanto el cliente volvía a pedir el
        # álbum -- el job seguía `queued` en la base, pero la fila volvía a
        # proyectar `not_available` porque `own_active_job_phase` llegaba fijo
        # en `None` (ver el informe de este arreglo).
        try:
            own_acquisition_states = (
                await acquisition_service.read_own_track_acquisition_states(
                    user_id=session.user_id,
                    track_ids=[track.id for track in detail.tracks],
                )
            )
        except DatabaseUnavailableError:
            logger.error(
                "catalog.album.get: base de datos no disponible al leer "
                "el estado de descarga propio (request_id=%s)",
                request_id,
            )
            return _database_unavailable_response(request_id)

        return JSONResponse(
            status_code=200,
            content=_album_detail_body(
                detail,
                permissions=effective.permissions,
                own_acquisition_states=own_acquisition_states,
            ),
        )

    return router
