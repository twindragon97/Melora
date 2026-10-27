"""Páginas externas de álbum y artista (M7 S21 y S22, `m7-search.md` §3.1.1).

```
GET /api/v1/external/albums/{browse_id}
GET /api/v1/external/artists/{browse_id}
```

Un álbum o artista que aún no es del servidor. Solo lectura: no escriben en el
catálogo ni en la auditoría. Solo exigen sesión (`requires_session_only`).

**`browse_id`.** Es entrada no confiable que acaba en el proveedor: se valida aquí
con la regla del propio proveedor (`is_album_browse_id`, `is_artist_browse_id`) y,
fuera de forma, es 422 **sin llamar al proveedor ni gastar cupo**.

**Sin 404.** Inexistente, proveedor caído o respuesta rota son lo mismo: 200 con
`external.status = "unavailable"`, el recurso `null` y las listas vacías. Con el
límite por usuario lleno, 200 con `rate_limited`, nunca 429. El limitador es el
de la búsqueda (la misma instancia de `ExternalSearchService`).

**Pistas.** Las del álbum y las `top_tracks` del artista pasan por el filtro único
de S13 (`split_external_tracks`): las que ya son del servidor salen como fila de
pista del catálogo, el resto como fila externa, siempre en el orden del
proveedor y cada `video_id` una sola vez (`_compose_tracks`).

**Conexiones (§4.3 punto 8).** Primero el proveedor, sin conexión; después, solo
si hay pistas que cruzar, una conexión corta.

**Estado del usuario (S17, D-205).** La página de artista lleva `user_state`
(`is_followed`, `followed_at`) y `available_actions` (`follow_artist` con
`library.manage.own`). Seguir es por identidad: cuenta seguir este canal o el
artista del catálogo al que corresponde (`follow_identity`). Una conexión corta
**después** del proveedor, como las pistas; la página degradada no lo lleva.

**Álbum (S20').** La página de álbum lleva `user_state {is_saved, saved_at}` y
`available_actions` (`save_album` con `library.manage.own`), con la misma
mecánica; sin identidad de álbum (D-207).

**Lookup (M10 v2 S1).** `POST /api/v1/catalog/track-rows/lookup` devuelve, por
`video_id`, la fila de pista del catálogo o `null`. Solo base de datos: sin
proveedor ni cupo (sondeo del álbum externo). Misma visibilidad y misma fila que
las páginas (`compose_catalog_rows_by_video_id`).

**Género (S15).** `GET /api/v1/genres/{genre}` (§3.1.3) vive aquí porque es el
mismo patrón: `genre` fuera de `GenreKey` es 422 sin proveedor ni cupo, y las
pistas pasan por `_compose_tracks`.

**Privacidad.** El `browse_id` no va a ningún registro propio y queda tapado en
la línea de acceso. El género sí puede aparecer (en la línea de acceso y en los
avisos del proveedor): son tres categorías públicas, no dato del usuario.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from collections.abc import Awaitable, Callable, Sequence
from typing import Annotated
from uuid import UUID

from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import JSONResponse
from starlette.background import BackgroundTask, BackgroundTasks
from pydantic import BaseModel, Field, field_validator
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from melora.catalog.album_copy_read import AlbumCopy, load_album_copy
from melora.catalog.artist_identity import resolve_catalog_artists
from melora.data.versioned_read import versioned_read
from melora.interfaces.http.catalog_rows import (
    CatalogRowInputs,
    catalog_row,
    load_catalog_row_inputs,
    on_server_track_rows,
    row_permissions,
)
from melora.identity.permission_store import PermissionStore, UnknownUserError
from melora.identity.permissions import Permission, Role
from melora.identity.session_validation import AuthenticatedSession
from melora.interfaces.http.artwork_serving import (
    ArtworkServing,
    RequestArtwork,
    external_source,
    touch_task_of,
)
from melora.interfaces.http.album_refresh import DEFAULT_MAX_AGE, AlbumRefresher, needs_refresh
from melora.interfaces.http.authentication import require_session
from melora.interfaces.http.capability import requires_session_only
from melora.interfaces.http.external_search import (
    ExternalSearchService,
    ExternalStatus,
)
from melora.interfaces.http.external_track_filter import (
    ExternalTrackRow,
    SplitTracks,
    split_external_tracks,
)
from melora.acquisition.bulk_store import find_own_live_items_by_video_id
from melora.acquisition.visible_tracks import find_visible_catalog_tracks
from melora.catalog.availability import TrackAvailability
from melora.interfaces.http.artist_on_server import ArtistOnServer, load_artist_on_server
from melora.interfaces.http.follow_identity import followed_at_of_identity
from melora.interfaces.http.list_bulk import (
    ListBulkInfo,
    external_album_source,
    load_list_bulk_info,
)
from melora.interfaces.http.local_track_search import strongest_own_item_phase
from melora.interfaces.http.track_row import (
    RowAvailability,
    RowAvailabilityInputs,
    derive_row_availability,
    download_summary,
)
from melora.interfaces.http.problem_json import problem_response
from melora.interfaces.http.progress_cache_access import progress_cache_of
from melora.interfaces.http.rate_limit import RETRY_AFTER_HEADER
from melora.interfaces.http.refresh_session_rate_limit import RefreshSessionRateLimiter
from melora.interfaces.http.routes.catalog import album_summary_body
from melora.interfaces.http.routes.search import (
    database_unavailable_response,
    request_id_of,
)
from melora.library.followed_external_artist_store import followed_at_of_external_artist
from melora.library.saved_album_store import saved_at_of_album
from melora.library.saved_external_album_store import saved_at_of_external_album
from melora.media.artwork_store import SourceRef
from melora.platform.errors import DatabaseUnavailableError
from melora.platform.timestamps import format_contract_timestamp
from melora.providers.catalog import (
    AlbumDetail,
    AlbumRef,
    CandidateTrack,
    GenreKey,
    ImageRef,
    resolve_language,
)
from melora.providers.catalog import is_album_browse_id
from melora.providers.youtube_music import is_artist_browse_id
from melora.realtime.progress_cache import ProgressCache

logger = logging.getLogger(__name__)

#: `?language=` de la página del artista: `en`, `es`, `pt-BR`. Mal formado es 422;
#: bien formado pero fuera de la lista blanca se resuelve a `en` (design §C.2).
_LANGUAGE_PATTERN = r"^[a-z]{2}(-[A-Z]{2})?$"


def _external_download_state(items: list[tuple[str, str | None]]) -> RowAvailability:
    """Estado de una fila del proveedor (sin pista del catálogo) según el item
    de lote **propio** que la cubre; sin item, `not_available` (m14 §3.5).
    """
    return derive_row_availability(
        RowAvailabilityInputs(
            shared_availability=TrackAvailability.METADATA_ONLY,
            has_own_pending_pick=False,
            own_active_job_phase=None,
            own_last_attempt_failed=False,
            own_batch_item_phase=strongest_own_item_phase(items),
        )
    )


def _external_track_body(
    track: ExternalTrackRow, download_state: RowAvailability
) -> dict[str, object]:
    """Fila del proveedor. **Nunca lleva la clave `track`**: los clientes
    instalados distinguen filas externas de filas del catálogo por esa clave.
    `download_state` es aditivo (m14 §14 Q2). `artwork` sale a `null` y la ruta lo
    rellena tras registrar las imágenes (M27 S9a).
    """
    return {
        "download_state": download_state.value,
        "video_id": track.video_id,
        "title": track.title,
        "artists": list(track.artists),
        "album_title": track.album_title,
        "duration_ms": track.duration_ms,
        "explicit": track.explicit,
        "artwork": None,
    }


def _external_album_body(
    album: AlbumRef, artwork: RequestArtwork | None = None
) -> dict[str, object]:
    return {
        "browse_id": album.browse_id,
        "title": album.title,
        "artists": list(album.artists),
        "year": album.year,
        "artwork": None if artwork is None else artwork.external_artwork(album.images, "cover"),
    }


def _external_rows_with_images(
    rows: list[dict[str, object]], candidates: Sequence[CandidateTrack]
) -> list[tuple[dict[str, object], tuple[ImageRef, ...]]]:
    """Las filas del proveedor (las que no llevan `track`) con las imágenes de su candidato."""
    images_by_video_id = {candidate.video_id: candidate.images for candidate in candidates}
    return [
        (row, images_by_video_id.get(str(row["video_id"]), ()))
        for row in rows
        if "track" not in row
    ]


async def _load_artwork_or_problem(
    artwork: ArtworkServing | None,
    session: AuthenticatedSession,
    sources: list[SourceRef | None],
    request_id: str | None,
    *,
    track_ids: Sequence[UUID] = (),
    album_ids: Sequence[UUID] = (),
    pinned_album_id: UUID | None = None,
) -> RequestArtwork | None | JSONResponse:
    """Registra las imágenes de la respuesta (un `upsert`, fuera de la transacción de
    lectura) y devuelve las carátulas ya firmadas para esta sesión; `None` sin servicio.

    `track_ids` y `album_ids` son las filas del servidor de la misma página («On your
    server»): se resuelven en la misma carga, como en la página del artista del catálogo.
    """
    if artwork is None:
        return None
    return await _lookup_or_problem(
        lambda: artwork.load(
            session,
            external_sources=sources,
            track_ids=track_ids,
            album_ids=album_ids,
            pinned_album_id=pinned_album_id,
        ),
        request_id,
    )


def _empty_album_body(status: ExternalStatus) -> dict[str, object]:
    # El cliente instalado solo conoce ok/unavailable/rate_limited: `not_found`
    # es para el servidor y al cliente le llega como `unavailable`.
    if status is ExternalStatus.NOT_FOUND:
        status = ExternalStatus.UNAVAILABLE
    return {"album": None, "tracks": [], "external": {"status": status.value}}


def _empty_artist_body(status: ExternalStatus) -> dict[str, object]:
    return {
        "artist": None,
        "top_tracks": [],
        "albums": [],
        "singles": [],
        "related": [],
        "external": {"status": status.value},
    }


async def compose_catalog_rows_by_video_id(
    engine: AsyncEngine,
    permission_store: PermissionStore,
    session: AuthenticatedSession,
    video_ids: Sequence[str],
    *,
    item_id_prefix: str,
    progress_cache: ProgressCache | None = None,
    artwork: ArtworkServing | None = None,
) -> tuple[dict[str, dict[str, object] | None], int, RequestArtwork | None]:
    """(`video_id` -> fila de pista del catálogo, o `None` si no es visible; versión; carátulas).

    La versión de «mis descargas» sale de la misma transacción que las
    proyecciones (`versioned_read`, spec m19 §1.2).

    Sólo base de datos: sin proveedor ni cupo. Usa la misma visibilidad
    (`find_visible_catalog_tracks`) y la misma fila (`catalog_row`) que las
    páginas externas. La posición es la del `video_id` en la petición.
    Con `artwork`, una sola carga (fuera de la transacción de lectura) sirve las
    carátulas de las filas: el cliente sustituye la fila de la página por ésta, así
    que sin ellas la carátula que el usuario ya veía se pisaría con `null`.
    """
    async with versioned_read(engine, user_id=session.user_id) as (connection, version):
        track_by_video_id = await find_visible_catalog_tracks(
            connection, user_id=session.user_id, video_ids=video_ids
        )
        catalog = await load_catalog_row_inputs(
            connection, session, list(track_by_video_id.values()), progress_cache
        )
    permissions = await row_permissions(permission_store, session, catalog)
    request_artwork = (
        None
        if artwork is None
        else await artwork.load(session, track_ids=list(track_by_video_id.values()))
    )

    rows: dict[str, dict[str, object] | None] = {}
    for position, video_id in enumerate(video_ids, start=1):
        track_id = track_by_video_id.get(video_id)
        rows[video_id] = (
            None
            if track_id is None
            else catalog_row(
                catalog,
                permissions,
                track_id,
                item_id=f"{item_id_prefix}-{position}",
                position=position,
                video_id=video_id,
                artwork=request_artwork,
            )
        )
    return rows, version, request_artwork


@dataclass(frozen=True, slots=True)
class _TrackPageInputs:
    split: SplitTracks
    catalog: CatalogRowInputs
    own_items_by_video_id: dict[str, list[tuple[str, str | None]]]


async def _read_track_page_inputs(
    connection: AsyncConnection,
    session: AuthenticatedSession,
    candidates: tuple[CandidateTrack, ...],
    progress_cache: ProgressCache | None = None,
) -> _TrackPageInputs:
    """Las lecturas que deciden la disponibilidad de las filas de una página externa."""
    split = await split_external_tracks(connection, user_id=session.user_id, candidates=candidates)
    catalog = await load_catalog_row_inputs(
        connection, session, [match.track_id for match in split.catalog], progress_cache
    )
    own_items_by_video_id = await find_own_live_items_by_video_id(
        connection,
        user_id=session.user_id,
        video_ids=[row.video_id for row in split.external],
    )
    return _TrackPageInputs(split, catalog, own_items_by_video_id)


def _external_sources(
    inputs: _TrackPageInputs, candidates: tuple[CandidateTrack, ...]
) -> list[SourceRef | None]:
    """Las imágenes de las filas del proveedor, conocidas antes de componer las filas."""
    external_video_ids = {row.video_id for row in inputs.split.external}
    return [
        external_source(candidate.images, "cover")
        for candidate in candidates
        if candidate.video_id in external_video_ids
    ]


def _catalog_track_ids(inputs: _TrackPageInputs) -> list[UUID]:
    return [match.track_id for match in inputs.split.catalog]


async def _compose_tracks(
    engine: AsyncEngine,
    permission_store: PermissionStore,
    session: AuthenticatedSession,
    candidates: tuple[CandidateTrack, ...],
    *,
    item_id_prefix: str,
    progress_cache: ProgressCache | None = None,
    artwork: ArtworkServing | None = None,
) -> tuple[list[dict[str, object]], RequestArtwork | None]:
    """Una conexión corta: cruza con el catálogo y compone en el orden del proveedor.

    Sin candidatos no abre ninguna conexión. Álbum y artista externos no pasan
    por aquí: leen con `_read_track_page_inputs` dentro de su `versioned_read`.
    Con `artwork`, una sola carga sirve las carátulas de las filas del catálogo y registra
    las imágenes de las del proveedor, como en álbum y artista.
    """
    if not candidates:
        return [], None
    async with engine.connect() as connection:
        inputs = await _read_track_page_inputs(connection, session, candidates, progress_cache)
    request_artwork = (
        None
        if artwork is None
        else await artwork.load(
            session,
            external_sources=_external_sources(inputs, candidates),
            track_ids=_catalog_track_ids(inputs),
        )
    )
    rows = await _compose_rows(
        permission_store,
        session,
        candidates,
        inputs,
        item_id_prefix=item_id_prefix,
        artwork=request_artwork,
    )
    if request_artwork is not None:
        for row, images in _external_rows_with_images(rows, candidates):
            row["artwork"] = request_artwork.external_artwork(images, "cover")
    return rows, request_artwork


async def _compose_rows(
    permission_store: PermissionStore,
    session: AuthenticatedSession,
    candidates: tuple[CandidateTrack, ...],
    inputs: _TrackPageInputs,
    *,
    item_id_prefix: str,
    artwork: RequestArtwork | None = None,
) -> list[dict[str, object]]:
    """Compone las filas, en el orden del proveedor, con lo ya leído.

    `artwork` sólo alcanza a las filas del catálogo; las del proveedor reciben la suya
    después (`_external_rows_with_images`).
    """
    split, catalog = inputs.split, inputs.catalog
    own_items_by_video_id = inputs.own_items_by_video_id
    permissions = await row_permissions(permission_store, session, catalog)

    catalog_by_video_id = {match.video_id: match.track_id for match in split.catalog}
    external_by_video_id = {row.video_id: row for row in split.external}
    rows: list[dict[str, object]] = []
    seen: set[str] = set()
    for candidate in candidates:
        video_id = candidate.video_id
        if video_id in seen:
            continue
        position = len(rows) + 1
        track_id = catalog_by_video_id.get(video_id)
        if track_id is not None:
            row = catalog_row(
                catalog,
                permissions,
                track_id,
                item_id=f"{item_id_prefix}-{position}",
                position=position,
                video_id=video_id,
                artwork=artwork,
            )
            if row is None:
                continue
            rows.append(row)
        elif video_id in external_by_video_id:
            rows.append(
                _external_track_body(
                    external_by_video_id[video_id],
                    _external_download_state(own_items_by_video_id.get(video_id, [])),
                )
            )
        else:
            continue
        seen.add(video_id)
    return rows


async def _compose_or_problem(
    engine: AsyncEngine,
    permission_store: PermissionStore,
    session: AuthenticatedSession,
    candidates: tuple[CandidateTrack, ...],
    *,
    item_id_prefix: str,
    request_id: str | None,
    progress_cache: ProgressCache | None = None,
    artwork: ArtworkServing | None = None,
) -> tuple[list[dict[str, object]], RequestArtwork | None] | JSONResponse:
    try:
        return await _compose_tracks(
            engine,
            permission_store,
            session,
            candidates,
            item_id_prefix=item_id_prefix,
            progress_cache=progress_cache,
            artwork=artwork,
        )
    except UnknownUserError:
        logger.warning("external page: la cuenta ya no existe (request_id=%s)", request_id)
        return problem_response(
            status_code=401,
            title="No autenticado",
            code="auth.session_revoked",
            detail="La sesión ha terminado.",
            request_id=request_id,
        )
    except (OSError, SQLAlchemyError, DatabaseUnavailableError):
        # Nunca registrar la excepción aquí: `str(SQLAlchemyError)` incluye los
        # parámetros, o sea lo que el usuario pidió.
        logger.error("external page: base de datos no disponible (request_id=%s)", request_id)
        return database_unavailable_response(request_id)


async def _artist_user_state(
    engine: AsyncEngine,
    permission_store: PermissionStore,
    session: AuthenticatedSession,
    browse_id: str,
    progress_cache: ProgressCache | None = None,
) -> tuple[dict[str, object], list[str], _OnYourServerInputs]:
    """`user_state`, `available_actions` y lo de `on_your_server` de la página externa del artista.

    D-205 para lo primero. `on_your_server` (M10 v2 S4) va siempre: vacío y con total 0
    si el canal no es de ningún artista del catálogo o no hay nada visible. Todo en la
    misma conexión corta, tras el proveedor; las filas pasan por `catalog_row`, la
    misma de las demás páginas.
    """
    async with engine.connect() as connection:
        external_at = await followed_at_of_external_artist(connection, session.user_id, browse_id)
        catalog_artist_id = (await resolve_catalog_artists(connection, [browse_id])).get(browse_id)
        catalog_at = (
            await followed_at_of_identity(connection, session.user_id, catalog_artist_id)
            if catalog_artist_id is not None
            else None
        )
        found = await load_artist_on_server(
            connection,
            user_id=session.user_id,
            artist_ids=[] if catalog_artist_id is None else [catalog_artist_id],
        )
        catalog = await load_catalog_row_inputs(
            connection, session, found.track_ids, progress_cache
        )
    followed_dates = [date for date in (external_at, catalog_at) if date is not None]
    followed_at = min(followed_dates) if followed_dates else None
    permissions = (await permission_store.load(session.user_id, Role(session.role))).permissions
    user_state: dict[str, object] = {
        "is_followed": followed_at is not None,
        "followed_at": format_contract_timestamp(followed_at) if followed_at is not None else None,
    }
    actions = ["follow_artist"] if Permission.LIBRARY_MANAGE_OWN in permissions else []
    # Mismo criterio que `row_permissions`, sin volver a cargar lo ya cargado.
    rows_permissions = permissions if catalog.metadata else frozenset()
    return user_state, actions, _OnYourServerInputs(found, catalog, rows_permissions)


@dataclass(frozen=True)
class _OnYourServerInputs:
    """Lo leído para «On your server»; las filas se arman tras cargar las carátulas."""

    found: ArtistOnServer
    catalog: CatalogRowInputs
    permissions: frozenset[Permission]

    def body(self, artwork: RequestArtwork | None) -> dict[str, object]:
        return {
            "tracks": on_server_track_rows(
                self.found,
                self.catalog,
                self.permissions,
                item_id_prefix="external-artist-on-server",
                artwork=artwork,
            ),
            "albums": [
                album_summary_body(
                    album, None if artwork is None else artwork.album_artwork(album.id)
                )
                for album in self.found.albums
            ],
            "total_tracks": self.found.total_tracks,
        }


async def _album_user_state(
    engine: AsyncEngine,
    permission_store: PermissionStore,
    session: AuthenticatedSession,
    browse_id: str,
    album_id: UUID | None = None,
) -> tuple[dict[str, object], list[str]]:
    """`user_state` y `available_actions` de la página externa del álbum (D-207, D-257).

    Con copia (`album_id`), guardado es una fila de `saved_album` **o** una heredada de
    `saved_external_album` mientras la conversión de arranque (S6) no la haya movido; gana
    la fecha de `saved_album`. Guardar sólo exige `library.manage.own`. Sin copia, sólo
    cuenta la heredada y guardar crearía la copia, así que exige además `downloads.request`.
    """
    async with engine.connect() as connection:
        saved_at = (
            await saved_at_of_album(connection, session.user_id, album_id)
            if album_id is not None
            else None
        )
        if saved_at is None:
            saved_at = await saved_at_of_external_album(connection, session.user_id, browse_id)
    permissions = (await permission_store.load(session.user_id, Role(session.role))).permissions
    user_state: dict[str, object] = {
        "is_saved": saved_at is not None,
        "saved_at": format_contract_timestamp(saved_at) if saved_at is not None else None,
    }
    required = {Permission.LIBRARY_MANAGE_OWN}
    if album_id is None:
        required.add(Permission.DOWNLOADS_REQUEST)
    actions = ["save_album"] if required <= permissions else []
    return user_state, actions


async def _read_album_copy(engine: AsyncEngine, browse_id: str) -> AlbumCopy | None:
    """La copia del catálogo de `browse_id`, en una conexión corta y antes del proveedor."""
    async with engine.connect() as connection:
        return await load_album_copy(connection, browse_id)


async def _copy_page_inputs(
    engine: AsyncEngine,
    session: AuthenticatedSession,
    copy: AlbumCopy,
    browse_id: str,
    progress_cache: ProgressCache | None = None,
) -> tuple[CatalogRowInputs, ListBulkInfo, int]:
    """Como `_album_page_inputs`, pero las filas salen de la copia: sin proveedor."""
    async with versioned_read(engine, user_id=session.user_id) as (connection, version):
        catalog = await load_catalog_row_inputs(
            connection, session, [position.track_id for position in copy.positions], progress_cache
        )
        bulk_info = await load_list_bulk_info(
            connection, user_id=session.user_id, source=external_album_source(browse_id)
        )
    return catalog, bulk_info, version


def _copy_rows(
    copy: AlbumCopy,
    catalog: CatalogRowInputs,
    permissions: frozenset[Permission],
    artwork: RequestArtwork | None,
) -> list[dict[str, object]]:
    """Las filas de la copia en orden; una pista no visible no sale.

    Una posición que el proveedor ya no lista lleva `upstream: {"available": false}`
    (sin fecha: [A3]) y no ofrece descarga, porque no hay de dónde bajarla (D-258).
    """
    rows: list[dict[str, object]] = []
    for position in copy.positions:
        number = len(rows) + 1
        row = catalog_row(
            catalog,
            permissions,
            position.track_id,
            item_id=f"external-album-{number}",
            position=number,
            video_id=position.video_id,
            artwork=artwork,
        )
        if row is None:
            continue
        if position.is_missing_upstream:
            row["upstream"] = {"available": False}
            row["available_actions"] = [
                action
                for action in row["available_actions"]  # type: ignore[attr-defined]
                if action != "download"
            ]
        rows.append(row)
    return rows


def _background_of(*tasks: BackgroundTask | None) -> BackgroundTasks | None:
    """Une las tareas presentes en una sola de la respuesta; ninguna, `None`.

    `touch_task_of` y el refresco de la copia conviven: ninguno sustituye al otro.
    """
    present = [task for task in tasks if task is not None]
    if not present:
        return None
    return BackgroundTasks(present)


async def _serve_album_copy(
    engine: AsyncEngine,
    permission_store: PermissionStore,
    artwork: ArtworkServing | None,
    request: Request,
    session: AuthenticatedSession,
    browse_id: str,
    copy: AlbumCopy,
    refresh_task: BackgroundTask | None = None,
) -> AlbumPage | JSONResponse:
    """`GET /external/albums/{browse_id}` con copia leída (D-257.3): cero llamadas al proveedor.

    Mismo cuerpo que la página viva; añade `album.album_id` y `upstream` en las filas marcadas.
    """
    request_id = request_id_of(request)
    state = await _user_state_or_problem(
        lambda: _album_user_state(engine, permission_store, session, browse_id, copy.album_id),
        request_id,
    )
    if isinstance(state, JSONResponse):
        return state
    user_state, actions = state
    page = await _lookup_or_problem(
        lambda: _copy_page_inputs(engine, session, copy, browse_id, progress_cache_of(request)),
        request_id,
    )
    if isinstance(page, JSONResponse):
        return page
    catalog, bulk_info, version = page
    request_artwork = await _load_artwork_or_problem(
        artwork,
        session,
        [],
        request_id,
        track_ids=[position.track_id for position in copy.positions],
        album_ids=[copy.album_id],
        pinned_album_id=copy.album_id,
    )
    if isinstance(request_artwork, JSONResponse):
        return request_artwork
    permissions = await _lookup_or_problem(
        lambda: row_permissions(permission_store, session, catalog), request_id
    )
    if isinstance(permissions, JSONResponse):
        return permissions
    tracks = _copy_rows(copy, catalog, permissions, request_artwork)
    return AlbumPage(
        source="copy",
        album_id=copy.album_id,
        background=_background_of(touch_task_of(artwork, request_artwork), refresh_task),
        content={
            "version": version,
            "user_state": user_state,
            "available_actions": actions,
            "album": {
                "browse_id": browse_id,
                "album_id": str(copy.album_id),
                "title": copy.title,
                "artists": [] if copy.artist_name is None else [copy.artist_name],
                "year": copy.release_year,
                "artwork": (
                    None if request_artwork is None else request_artwork.album_artwork(copy.album_id)
                ),
            },
            "tracks": tracks,
            **external_album_list_blocks(
                browse_id, [row for row in tracks if not _is_withdrawn_without_audio(row)], bulk_info
            ),
            "external": {"status": ExternalStatus.OK.value},
        },
    )


@dataclass(frozen=True, slots=True)
class AlbumPage:
    """El cuerpo (forma de la página externa) de un álbum de YouTube Music, ya compuesto.

    `source` es `copy` si salió de la copia sin proveedor y `youtube_music` si se consultó
    la página viva (sin copia, o con copia sin lista). Lo comparten la ruta externa y
    `GET /albums/{ref}`, que cada una viste a su manera.
    """

    source: str
    album_id: UUID | None
    content: dict[str, object]
    background: BackgroundTasks | None


async def serve_external_album(
    engine: AsyncEngine,
    permission_store: PermissionStore,
    external_search: ExternalSearchService,
    artwork: ArtworkServing | None,
    album_refresher: AlbumRefresher | None,
    album_refresh_max_age: timedelta,
    request: Request,
    session: AuthenticatedSession,
    browse_id: str,
    copy: AlbumCopy | None,
) -> AlbumPage | JSONResponse:
    """Copia sin proveedor si tiene lista; si no, la página viva (D-257 §3.2 pasos 2-5)."""
    request_id = request_id_of(request)
    # Sin copia nunca se refresca: abrir la página no crea copias (§3.2 paso 2).
    refresh_task = (
        BackgroundTask(album_refresher.refresh, browse_id)
        if album_refresher is not None
        and copy is not None
        and needs_refresh(copy.fetched_at, datetime.now(UTC), album_refresh_max_age)
        else None
    )
    if copy is not None and copy.fetched_at is not None:
        return await _serve_album_copy(
            engine, permission_store, artwork, request, session, browse_id, copy, refresh_task
        )
    # Con copia sin lista (`fetched_at` NULL), S5 completa la lista al fondo con `refresh_task`.
    album_id = None if copy is None else copy.album_id
    fetched = await external_search.fetch_album(user_id=session.user_id, browse_id=browse_id)
    if fetched.album is None:
        return AlbumPage(
            source="youtube_music",
            album_id=album_id,
            background=None,
            content=_empty_album_body(fetched.status),
        )

    album = fetched.album
    state = await _user_state_or_problem(
        lambda: _album_user_state(engine, permission_store, session, browse_id, album_id),
        request_id,
    )
    if isinstance(state, JSONResponse):
        return state
    user_state, actions = state
    page = await _lookup_or_problem(
        lambda: _album_page_inputs(engine, session, album, progress_cache_of(request)),
        request_id,
    )
    if isinstance(page, JSONResponse):
        return page
    track_inputs, bulk_info, version = page
    request_artwork = await _load_artwork_or_problem(
        artwork,
        session,
        [
            external_source(album.images, "cover"),
            *_external_sources(track_inputs, album.tracks),
        ],
        request_id,
        track_ids=_catalog_track_ids(track_inputs),
    )
    if isinstance(request_artwork, JSONResponse):
        return request_artwork
    composed = await _lookup_or_problem(
        lambda: _compose_rows(
            permission_store,
            session,
            album.tracks,
            track_inputs,
            item_id_prefix="external-album",
            artwork=request_artwork,
        ),
        request_id,
    )
    if isinstance(composed, JSONResponse):
        return composed
    tracks = composed
    album_artwork = (
        None if request_artwork is None else request_artwork.external_artwork(album.images, "cover")
    )
    if request_artwork is not None:
        for row, images in _external_rows_with_images(tracks, album.tracks):
            own = request_artwork.external_artwork(images, "cover")
            # YouTube Music no da miniatura por pista en un álbum: hereda la del álbum,
            # como las filas del catálogo (cadena pista -> álbum).
            if own is None and album_artwork is not None:
                own = {**album_artwork, "inherited": "album"}
            row["artwork"] = own
    return AlbumPage(
        source="youtube_music",
        album_id=album_id,
        background=_background_of(touch_task_of(artwork, request_artwork), refresh_task),
        content={
            "version": version,
            "user_state": user_state,
            "available_actions": actions,
            "album": {
                "browse_id": album.browse_id,
                "title": album.title,
                "artists": [artist.name for artist in album.artists],
                "year": album.year,
                "artwork": album_artwork,
            },
            "tracks": tracks,
            **external_album_list_blocks(browse_id, tracks, bulk_info),
            "external": {"status": fetched.status.value},
        },
    )


def _is_withdrawn_without_audio(row: dict[str, object]) -> bool:
    """Fila marcada `upstream.available=false` y sin audio en el servidor.

    No hay de dónde bajarla y el lote de la copia la excluye, así que no cuenta
    como «falta» en el resumen. Con audio (`availability` distinta de `not_available`)
    sí cuenta, como disponible.
    """
    return "upstream" in row and row["availability"] == RowAvailability.NOT_AVAILABLE.value


async def _album_page_inputs(
    engine: AsyncEngine,
    session: AuthenticatedSession,
    album: AlbumDetail,
    progress_cache: ProgressCache | None = None,
) -> tuple[_TrackPageInputs, ListBulkInfo, int]:
    """Lecturas, lote activo y versión del álbum externo en una sola transacción
    (`versioned_read`, spec m19 §1.2). Va **después** del proveedor: dentro no
    cabe E/S externa. Las filas se componen luego, con las carátulas ya cargadas.
    """
    async with versioned_read(engine, user_id=session.user_id) as (connection, version):
        inputs = await _read_track_page_inputs(connection, session, album.tracks, progress_cache)
        bulk_info = await load_list_bulk_info(
            connection, user_id=session.user_id, source=external_album_source(album.browse_id)
        )
    return inputs, bulk_info, version


async def _artist_top_tracks_inputs(
    engine: AsyncEngine,
    session: AuthenticatedSession,
    candidates: tuple[CandidateTrack, ...],
    progress_cache: ProgressCache | None = None,
) -> tuple[_TrackPageInputs, int]:
    """Lecturas de `top_tracks` y versión en una sola transacción, tras el proveedor."""
    async with versioned_read(engine, user_id=session.user_id) as (connection, version):
        inputs = await _read_track_page_inputs(connection, session, candidates, progress_cache)
    return inputs, version


async def _user_state_or_problem(
    load_state: Callable[[], Awaitable[tuple[dict[str, object], list[str]]]],
    request_id: str | None,
) -> tuple[dict[str, object], list[str]] | JSONResponse:
    return await _lookup_or_problem(load_state, request_id)


def external_album_list_blocks(
    browse_id: str, tracks: list[dict[str, object]], bulk_info: ListBulkInfo
) -> dict[str, object]:
    """`track_list`, `active_bulk` y `download_summary` de la página del álbum externo.

    El resumen se calcula sobre las filas ya compuestas (catálogo y proveedor): el
    estado de una fila del catálogo es su `availability`, el de una del proveedor
    su `download_state`.
    """
    states = [
        RowAvailability(str(row["availability"] if "track" in row else row["download_state"]))
        for row in tracks
    ]
    keys = [
        (
            UUID(str(row["track_id"])) if "track_id" in row else None,
            None if row.get("video_id") is None else str(row["video_id"]),
            state,
        )
        for row, state in zip(tracks, states, strict=True)
    ]
    return {
        "track_list": {
            "kind": "external_album",
            "id": browse_id,
            "supports_bulk_download": True,
            "revision": None,
        },
        "active_bulk": bulk_info.active_bulk,
        "download_summary": download_summary(
            states, cancelled=bulk_info.count_cancelled(keys)
        ),
    }


async def _lookup_or_problem[T](
    load: Callable[[], Awaitable[T]], request_id: str | None
) -> T | JSONResponse:
    """Ejecuta una lectura de base de datos y traduce sus dos fallos a problem+json."""
    try:
        return await load()
    except UnknownUserError:
        logger.warning("external page: la cuenta ya no existe (request_id=%s)", request_id)
        return problem_response(
            status_code=401,
            title="No autenticado",
            code="auth.session_revoked",
            detail="La sesión ha terminado.",
            request_id=request_id,
        )
    except (OSError, SQLAlchemyError, DatabaseUnavailableError):
        logger.error("external page: base de datos no disponible (request_id=%s)", request_id)
        return database_unavailable_response(request_id)


#: Mismo patrón que `routes/matching.py` y `routes/search_result_download.py`.
_VIDEO_ID_PATTERN = r"^[A-Za-z0-9_-]{11}$"
MAX_LOOKUP_VIDEO_IDS = 200


class TrackRowsLookupBody(BaseModel):
    model_config = {"extra": "forbid"}

    video_ids: list[Annotated[str, Field(pattern=_VIDEO_ID_PATTERN)]] = Field(
        min_length=1, max_length=MAX_LOOKUP_VIDEO_IDS
    )

    @field_validator("video_ids")
    @classmethod
    def _distinct(cls, value: list[str]) -> list[str]:
        if len(set(value)) != len(value):
            raise ValueError("video_ids no admite repetidos")
        return value


def _invalid_browse_id_response(request_id: str | None, what: str) -> JSONResponse:
    return problem_response(
        status_code=422,
        title="Solicitud no válida",
        code="validation_error",
        detail=f"El identificador {what} no tiene un formato válido.",
        request_id=request_id,
    )


def build_external_pages_router(
    engine: AsyncEngine,
    permission_store: PermissionStore,
    external_search: ExternalSearchService,
    track_rows_lookup_limiter: RefreshSessionRateLimiter,
    *,
    artwork: ArtworkServing | None = None,
    album_refresher: AlbumRefresher | None = None,
    album_refresh_max_age: timedelta = DEFAULT_MAX_AGE,
) -> APIRouter:
    """`external_search` es la misma instancia que usa la búsqueda: el cupo es uno.

    `album_refresher` (D-257 S5): sin él, la ruta nunca refresca copias.

    `track_rows_lookup_limiter` es solo de `POST /catalog/track-rows/lookup`.
    `artwork` (M27 S9a): sin él, las carátulas de álbum y artista externos van a `null`.
    El género queda fuera de S9a.
    """
    router = APIRouter()

    @router.get(
        "/api/v1/external/albums/{browse_id}",
        include_in_schema=False,
        **requires_session_only(),
    )
    async def get_external_album(
        browse_id: str,
        request: Request,
        session: AuthenticatedSession = Depends(require_session),
    ) -> JSONResponse:
        request_id = request_id_of(request)
        if not is_album_browse_id(browse_id):
            return _invalid_browse_id_response(request_id, "del álbum")

        copy = await _lookup_or_problem(lambda: _read_album_copy(engine, browse_id), request_id)
        if isinstance(copy, JSONResponse):
            return copy
        page = await serve_external_album(
            engine,
            permission_store,
            external_search,
            artwork,
            album_refresher,
            album_refresh_max_age,
            request,
            session,
            browse_id,
            copy,
        )
        if isinstance(page, JSONResponse):
            return page
        return JSONResponse(status_code=200, content=page.content, background=page.background)

    @router.get(
        "/api/v1/external/artists/{browse_id}",
        include_in_schema=False,
        **requires_session_only(),
    )
    async def get_external_artist(
        browse_id: str,
        request: Request,
        language: Annotated[str | None, Query(pattern=_LANGUAGE_PATTERN)] = None,
        session: AuthenticatedSession = Depends(require_session),
    ) -> JSONResponse:
        request_id = request_id_of(request)
        if not is_artist_browse_id(browse_id):
            return _invalid_browse_id_response(request_id, "del artista")

        fetched = await external_search.fetch_artist(
            user_id=session.user_id, browse_id=browse_id, language=resolve_language(language)
        )
        if fetched.artist is None:
            return JSONResponse(status_code=200, content=_empty_artist_body(fetched.status))

        artist = fetched.artist
        top = await _lookup_or_problem(
            lambda: _artist_top_tracks_inputs(
                engine, session, artist.top_tracks, progress_cache_of(request)
            ),
            request_id,
        )
        if isinstance(top, JSONResponse):
            return top
        top_inputs, version = top
        state = await _lookup_or_problem(
            lambda: _artist_user_state(
                engine, permission_store, session, browse_id, progress_cache_of(request)
            ),
            request_id,
        )
        if isinstance(state, JSONResponse):
            return state
        user_state, actions, on_server_inputs = state
        request_artwork = await _load_artwork_or_problem(
            artwork,
            session,
            [
                external_source(artist.images, "artist"),
                *_external_sources(top_inputs, artist.top_tracks),
                *(external_source(a.images, "cover") for a in (*artist.albums, *artist.singles)),
                *(external_source(r.images, "artist") for r in artist.related),
            ],
            request_id,
            track_ids=[*on_server_inputs.found.track_ids, *_catalog_track_ids(top_inputs)],
            album_ids=[album.id for album in on_server_inputs.found.albums],
        )
        if isinstance(request_artwork, JSONResponse):
            return request_artwork
        on_your_server = on_server_inputs.body(request_artwork)
        composed = await _lookup_or_problem(
            lambda: _compose_rows(
                permission_store,
                session,
                artist.top_tracks,
                top_inputs,
                item_id_prefix="external-artist",
                artwork=request_artwork,
            ),
            request_id,
        )
        if isinstance(composed, JSONResponse):
            return composed
        top_tracks = composed
        if request_artwork is not None:
            for row, images in _external_rows_with_images(top_tracks, artist.top_tracks):
                row["artwork"] = request_artwork.external_artwork(images, "cover")
        return JSONResponse(
            background=touch_task_of(artwork, request_artwork),
            status_code=200,
            content={
                "version": version,
                "user_state": user_state,
                "available_actions": actions,
                "on_your_server": on_your_server,
                "artist": {
                    "browse_id": artist.browse_id,
                    "name": artist.name,
                    "monthly_listeners": artist.monthly_listeners,
                    "description": artist.description,
                    "artwork": None
                    if request_artwork is None
                    else request_artwork.external_artwork(artist.images, "artist"),
                },
                "top_tracks": top_tracks,
                "albums": [_external_album_body(a, request_artwork) for a in artist.albums],
                "singles": [_external_album_body(a, request_artwork) for a in artist.singles],
                "related": [
                    {
                        "browse_id": r.browse_id,
                        "name": r.name,
                        "artwork": None
                        if request_artwork is None
                        else request_artwork.external_artwork(r.images, "artist"),
                    }
                    for r in artist.related
                ],
                "external": {"status": fetched.status.value},
            },
        )

    @router.post(
        "/api/v1/catalog/track-rows/lookup",
        include_in_schema=False,
        **requires_session_only(),
    )
    async def lookup_track_rows(
        body: TrackRowsLookupBody,
        request: Request,
        session: AuthenticatedSession = Depends(require_session),
    ) -> JSONResponse:
        request_id = request_id_of(request)
        allowed, retry_after_s = track_rows_lookup_limiter.hit(str(session.user_id))
        if not allowed:
            throttled = problem_response(
                status_code=429,
                title="Demasiadas peticiones",
                code="rate_limited",
                detail="Demasiadas consultas de pistas. Inténtalo de nuevo en un momento.",
                request_id=request_id,
                retry_after_s=retry_after_s,
            )
            throttled.headers[RETRY_AFTER_HEADER] = str(retry_after_s)
            return throttled
        looked_up = await _lookup_or_problem(
            lambda: compose_catalog_rows_by_video_id(
                engine,
                permission_store,
                session,
                body.video_ids,
                item_id_prefix="track-lookup",
                progress_cache=progress_cache_of(request),
                artwork=artwork,
            ),
            request_id,
        )
        if isinstance(looked_up, JSONResponse):
            return looked_up
        rows, version, request_artwork = looked_up
        return JSONResponse(
            background=touch_task_of(artwork, request_artwork),
            status_code=200,
            content={"version": version, "rows": rows},
        )

    @router.get(
        "/api/v1/genres/{genre}",
        include_in_schema=False,
        **requires_session_only(),
    )
    async def get_genre(
        genre: str,
        request: Request,
        session: AuthenticatedSession = Depends(require_session),
    ) -> JSONResponse:
        request_id = request_id_of(request)
        try:
            genre_key = GenreKey(genre)
        except ValueError:
            return _invalid_browse_id_response(request_id, "del género")

        fetched = await external_search.fetch_genre(user_id=session.user_id, genre=genre_key)
        composed = await _compose_or_problem(
            engine,
            permission_store,
            session,
            fetched.candidates,
            item_id_prefix=f"genre-{genre_key.value}",
            request_id=request_id,
            progress_cache=progress_cache_of(request),
            artwork=artwork,
        )
        if isinstance(composed, JSONResponse):
            return composed
        tracks, request_artwork = composed
        return JSONResponse(
            background=touch_task_of(artwork, request_artwork),
            status_code=200,
            content={
                "genre": genre_key.value,
                "tracks": tracks,
                "external": {"status": fetched.status.value},
            },
        )

    return router
