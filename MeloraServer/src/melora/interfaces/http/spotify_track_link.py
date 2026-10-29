"""Enlace de canción de Spotify -> pista del catálogo (M20 S8, spec §1.7 y §9).

Orden, de lo barato a lo caro:

1. Mapeo ya resuelto para la referencia de origen (de cualquiera): se abre la pista **sin llamar al
   proveedor**. La respuesta nunca dice de quién vino el mapeo (ADR-0032 §2).
2. Expediente abierto propio en `needs_choice`: hay que elegir versión, no se vuelve a buscar.
3. Si no, se lee la pista del proveedor (a través del puerto), se crea/reutiliza el expediente de
   importación propio y se resuelve **en la propia petición** con `ResolutionService.resolve_queued`
   (una sola búsqueda). No descarga (D-282.2).

Este módulo no nombra a Spotify: eso vive en el proveedor.
"""

from __future__ import annotations

import asyncio
import logging
import math
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import timedelta
from enum import StrEnum

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine

from melora.audit.search_result_audit import SEARCH_RESULT_CAP_WINDOW, next_search_result_slot_at
from melora.identity.permission_store import PermissionStore
from melora.identity.session_validation import AuthenticatedSession
from melora.interfaces.http.artwork_serving import ArtworkServing
from melora.interfaces.http.catalog_rows import catalog_row, load_catalog_row_inputs, row_permissions
from melora.library import playlist_import_store
from melora.matching import store as matching_store
from melora.matching.models import ResolutionState
from melora.matching.service import ResolutionService
from melora.providers.playlist_import import PlaylistImportProvider
from melora.providers.spotify_import import spotify_track_uri

logger = logging.getLogger(__name__)

#: Texto de `item_id` de la fila `open`: el cliente (`TrackListItemResponse.fromJson`) exige un
#: texto, y esta fila no pertenece a ninguna lista. (Corrige la letra de spec §9.5, `item_id = null`.)
LINK_ROW_ITEM_ID = "spotify-link"
LINK_ROW_POSITION = 0

#: Espera acotada (~5 s) a que la petición gemela deje el expediente fuera de `queued`.
QUEUED_WAIT_POLLS = 10
QUEUED_WAIT_POLL_INTERVAL_S = 0.5
QUEUED_WAIT_RETRY_AFTER_S = 2

_SELECT_VIDEO_ID_SQL =text("SELECT video_id FROM track_recording WHERE track_id = :track_id LIMIT 1")
_DATABASE_NOW_SQL = text("SELECT now()")


class TrackLinkOutcome(StrEnum):
    OPEN = "open"
    PICK = "pick"
    NOT_FOUND = "not_found"
    DAILY_LIMIT = "daily_limit"
    RATE_LIMITED = "rate_limited"
    UNAVAILABLE = "unavailable"


@dataclass(frozen=True, slots=True)
class TrackLinkResult:
    outcome: TrackLinkOutcome
    row: dict[str, object] | None = None
    resolution_id: uuid.UUID | None = None
    retry_after_s: int | None = None


class SpotifyTrackLinkService:
    def __init__(
        self,
        engine: AsyncEngine,
        permission_store: PermissionStore,
        provider: PlaylistImportProvider,
        resolution: ResolutionService,
        artwork: ArtworkServing | None,
        *,
        search_result_daily_cap: int,
        resolve_timeout_seconds: float,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._sleep = sleep
        self._resolve_timeout_seconds = resolve_timeout_seconds
        self._engine = engine
        self._permission_store = permission_store
        self._provider = provider
        self._resolution = resolution
        self._artwork = artwork
        self._search_result_daily_cap = search_result_daily_cap

    async def link(
        self,
        session: AuthenticatedSession,
        source_id: str,
        ensure_can_resolve: Callable[[], Awaitable[None]],
    ) -> TrackLinkResult:
        """`ensure_can_resolve` lanza si falta `downloads.request`; sólo se llama si hay que crear."""
        source_reference = spotify_track_uri(source_id)
        mapped = await self._mapped_track(source_reference)
        if mapped is not None:
            return await self._open(session, mapped)

        await ensure_can_resolve()
        track = await self._provider.read_track(source_id)
        resolution_id, track_id = await self._open_resolution(session.user_id, track)
        if track_id is not None:
            return await self._open(session, track_id)
        if await self._state_of(resolution_id, session.user_id) == ResolutionState.NEEDS_CHOICE.value:
            return TrackLinkResult(TrackLinkOutcome.PICK, resolution_id=resolution_id)

        # El mismo plazo total que el runner: sin él una búsqueda colgada retendría la petición.
        # Al vencer el expediente queda en `queued` y lo recoge el runner o el reintento.
        try:
            outcome = await asyncio.wait_for(
                self._resolution.resolve_queued(resolution_id, cap=self._search_result_daily_cap),
                timeout=self._resolve_timeout_seconds,
            )
        except TimeoutError:
            return TrackLinkResult(TrackLinkOutcome.UNAVAILABLE, retry_after_s=QUEUED_WAIT_RETRY_AFTER_S)
        if outcome.daily_cap:
            return TrackLinkResult(
                TrackLinkOutcome.DAILY_LIMIT, retry_after_s=await self._retry_after_s(session.user_id)
            )
        if outcome.state is ResolutionState.RESOLVED_AUTO and outcome.track_id is not None:
            return await self._open(session, outcome.track_id)
        if outcome.state is ResolutionState.NEEDS_CHOICE:
            return TrackLinkResult(TrackLinkOutcome.PICK, resolution_id=resolution_id)
        if outcome.state in (ResolutionState.NO_CANDIDATES, ResolutionState.INSUFFICIENT_METADATA):
            return TrackLinkResult(TrackLinkOutcome.NOT_FOUND)
        if outcome.rate_limited:
            return TrackLinkResult(TrackLinkOutcome.RATE_LIMITED)
        # `transient_failure`, o `queued` si otro camino cerró el expediente mientras se buscaba:
        # el mapeo puede existir ya; si no, el usuario reintenta.
        raced = await self._mapped_track(source_reference)
        if raced is not None:
            return await self._open(session, raced)
        if outcome.state is ResolutionState.QUEUED:
            return await self._await_other_path(session, resolution_id, source_reference)
        return TrackLinkResult(TrackLinkOutcome.UNAVAILABLE)

    async def _await_other_path(
        self, session: AuthenticatedSession, resolution_id: uuid.UUID, source_reference: str
    ) -> TrackLinkResult:
        """Otro camino (la petición gemela que ganó la carrera) tiene el expediente en `queued`:
        se espera, con relecturas acotadas y sin conexión abierta durante la espera, a que lo deje
        en su estado final y se responde lo mismo que ella."""
        for _ in range(QUEUED_WAIT_POLLS):
            await self._sleep(QUEUED_WAIT_POLL_INTERVAL_S)
            mapped = await self._mapped_track(source_reference)
            if mapped is not None:
                return await self._open(session, mapped)
            state = await self._state_of(resolution_id, session.user_id)
            if state == ResolutionState.NEEDS_CHOICE.value:
                return TrackLinkResult(TrackLinkOutcome.PICK, resolution_id=resolution_id)
            if state in (ResolutionState.NO_CANDIDATES.value, ResolutionState.INSUFFICIENT_METADATA.value):
                return TrackLinkResult(TrackLinkOutcome.NOT_FOUND)
            if state != ResolutionState.QUEUED.value:
                break
        return TrackLinkResult(TrackLinkOutcome.UNAVAILABLE, retry_after_s=QUEUED_WAIT_RETRY_AFTER_S)

    async def _mapped_track(self, source_reference: str) -> uuid.UUID | None:
        async with self._engine.connect() as connection:
            mapped = await matching_store.find_resolved_mapping(connection, source_reference)
        return None if mapped is None else mapped[1]

    async def _state_of(self, resolution_id: uuid.UUID, user_id: uuid.UUID) -> str | None:
        async with self._engine.connect() as connection:
            return await matching_store.read_state(
                connection, resolution_id, requested_by_user_id=user_id
            )

    async def _open_resolution(
        self, user_id: uuid.UUID, track
    ) -> tuple[uuid.UUID, uuid.UUID | None]:
        """Crea o reutiliza el expediente propio. Dos peticiones a la vez chocan con el índice
        único parcial de 0042: la perdedora relee el que ganó la otra."""
        for attempt in range(2):
            try:
                async with self._engine.begin() as connection:
                    return await playlist_import_store.open_track_resolution(connection, user_id, track)
            except IntegrityError:
                if attempt == 1:
                    raise
        raise AssertionError("inalcanzable")

    async def _retry_after_s(self, user_id: uuid.UUID) -> int:
        async with self._engine.connect() as connection:
            database_now = await connection.scalar(_DATABASE_NOW_SQL)
            slot = await next_search_result_slot_at(connection, user_id, database_now)
        wait = SEARCH_RESULT_CAP_WINDOW if slot is None else max(slot - database_now, timedelta(seconds=1))
        return math.ceil(wait.total_seconds())

    async def _open(self, session: AuthenticatedSession, track_id: uuid.UUID) -> TrackLinkResult:
        """La fila de pista del catálogo con la forma de `TrackListItemResponse` (spec §9.5)."""
        async with self._engine.connect() as connection:
            catalog = await load_catalog_row_inputs(connection, session, [track_id])
            video_id = await connection.scalar(_SELECT_VIDEO_ID_SQL, {"track_id": track_id})
        permissions = await row_permissions(self._permission_store, session, catalog)
        request_artwork = (
            None if self._artwork is None else await self._artwork.load(session, track_ids=[track_id])
        )
        row = catalog_row(
            catalog,
            permissions,
            track_id,
            item_id=LINK_ROW_ITEM_ID,
            position=LINK_ROW_POSITION,
            video_id=video_id,
            artwork=request_artwork,
        )
        if row is None:
            return TrackLinkResult(TrackLinkOutcome.NOT_FOUND)
        return TrackLinkResult(TrackLinkOutcome.OPEN, row=row)
