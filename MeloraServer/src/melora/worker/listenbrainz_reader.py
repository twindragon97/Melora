"""Lector de ListenBrainz y MusicBrainz para el grafo compartido, parte por artista.

En un turno reclama de una en una las filas `graph_artist` de ListenBrainz pendientes o vencidas, sólo para las
capacidades que `GraphProviderAccess.fetchable` permite, pide al adaptador, escribe con el escritor del grafo y
anota la salud por capacidad. No usa ningún vínculo de usuario: la demanda ya es compartida.

El token de instancia llega como parámetro de cada turno; no se guarda ni se escribe en ningún log.
"""

from __future__ import annotations

import random
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import Enum
from typing import Protocol

from melora.listenbrainz.graph_writer import (
    CONSERVED_RETRY,
    LISTENBRAINZ_EMPTY_REFRESH,
    LISTENBRAINZ_REFRESH,
    SIMILAR,
    STATUS_EMPTY,
    STATUS_OK,
    TAGS,
    TOP_TRACKS,
    ClaimedArtist,
)
from melora.personalization.graph_provider_access import (
    ARTIST_TAGS,
    ARTIST_TOP_TRACKS,
    LISTENBRAINZ,
    SIMILAR_ARTISTS,
    GraphProviderAccess,
)
from melora.providers.listenbrainz import (
    ArtistTag,
    ArtistTagsResult,
    ListenBrainzStatus,
    SimilarArtist,
    SimilarArtistsResult,
    TopRecording,
    TopRecordingsResult,
)

#: Las grabaciones top que se guardan por artista.
TOP_TRACKS_LIMIT = 50
#: Plazo de arrendamiento de una fila reclamada: si la petición falla o el proceso cae, vuelve a estar pendiente.
CLAIM_LEASE = timedelta(hours=1)
MAX_DUE_JITTER_FRACTION = 0.10
#: Filas por turno como máximo.
TURN_ROW_LIMIT = 20

#: Capacidad de salud -> tipo de fila del grafo, en el orden en que se atienden.
_KIND_BY_CAPABILITY = ((SIMILAR_ARTISTS, SIMILAR), (ARTIST_TAGS, TAGS), (ARTIST_TOP_TRACKS, TOP_TRACKS))
_FAILURE_STATUSES = frozenset(
    {
        ListenBrainzStatus.UNAVAILABLE,
        ListenBrainzStatus.TOKEN_REJECTED,
        ListenBrainzStatus.MALFORMED,
        ListenBrainzStatus.TOO_LARGE,
    }
)


class _Outcome(Enum):
    WRITTEN = "written"
    RATE_LIMITED = "rate_limited"
    FAILED = "failed"


class ListenBrainzReaderProvider(Protocol):
    async def similar_artists(self, artist_mbid: str) -> SimilarArtistsResult: ...

    async def top_recordings(
        self, artist_mbid: str, *, token: str | None, limit: int
    ) -> TopRecordingsResult: ...

    async def artist_tags(self, artist_mbid: str) -> ArtistTagsResult: ...


class ListenBrainzReaderStore(Protocol):
    async def claim(self, kind: str, *, lease: timedelta) -> ClaimedArtist | None: ...

    async def record_similar(
        self,
        artist_key: str,
        status: str,
        artists: Sequence[SimilarArtist],
        *,
        next_due_at: datetime,
        retry_due_at: datetime,
    ) -> bool: ...

    async def record_tags(
        self,
        artist_key: str,
        status: str,
        tags: Sequence[ArtistTag],
        *,
        next_due_at: datetime,
        retry_due_at: datetime,
    ) -> bool: ...

    async def record_top_tracks(
        self,
        artist_key: str,
        status: str,
        recordings: Sequence[TopRecording],
        *,
        next_due_at: datetime,
        retry_due_at: datetime,
    ) -> bool: ...


class ListenBrainzHealthStore(Protocol):
    async def record_success(self, capability: str) -> None: ...

    async def record_failure(self, capability: str, reason: str) -> None: ...


@dataclass(frozen=True, slots=True)
class ReaderTurn:
    """Lo que hizo un turno: filas escritas y, si se cortó por un límite del servicio, la capacidad."""

    rows_written: int
    rate_limited_capability: str | None = None


def requested_capabilities(access: GraphProviderAccess, *, has_token: bool) -> tuple[tuple[str, str], ...]:
    """Pares (capacidad, tipo de fila) que este turno puede pedir. Sin token no se piden las grabaciones top."""
    return tuple(
        (capability, kind)
        for capability, kind in _KIND_BY_CAPABILITY
        if LISTENBRAINZ in access.fetchable.get(capability, ())
        and (has_token or capability != ARTIST_TOP_TRACKS)
    )


class ListenBrainzArtistReader:
    def __init__(
        self,
        *,
        provider: ListenBrainzReaderProvider,
        store: ListenBrainzReaderStore,
        health: ListenBrainzHealthStore,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        jitter: Callable[[], float] = lambda: random.uniform(0.0, MAX_DUE_JITTER_FRACTION),
    ) -> None:
        self._provider = provider
        self._store = store
        self._health = health
        self._clock = clock
        self._jitter = jitter

    async def run_turn(
        self, access: GraphProviderAccess, *, token: str | None, max_rows: int = TURN_ROW_LIMIT
    ) -> ReaderTurn:
        has_token = bool(token and token.strip())
        capabilities = list(requested_capabilities(access, has_token=has_token))
        written = 0
        while capabilities and written < max_rows:
            progressed = False
            for capability, kind in list(capabilities):
                if written >= max_rows:
                    break
                claim = await self._store.claim(kind, lease=CLAIM_LEASE)
                if claim is None:
                    capabilities.remove((capability, kind))
                    continue
                outcome = await self._read(capability, claim, token)
                if outcome is _Outcome.RATE_LIMITED:
                    return ReaderTurn(written, capability)
                if outcome is _Outcome.FAILED:
                    # Una capacidad que falla no se vuelve a pedir en este turno.
                    capabilities.remove((capability, kind))
                    continue
                if outcome is _Outcome.WRITTEN:
                    written += 1
                progressed = True
            if not progressed:
                break
        return ReaderTurn(written)

    async def _read(self, capability: str, claim: ClaimedArtist, token: str | None) -> _Outcome:
        try:
            if capability == SIMILAR_ARTISTS:
                similar = await self._provider.similar_artists(claim.mbid)
                status, rows = similar.status, similar.artists
            elif capability == ARTIST_TAGS:
                tags = await self._provider.artist_tags(claim.mbid)
                status, rows = tags.status, tags.tags
            else:
                top = await self._provider.top_recordings(claim.mbid, token=token, limit=TOP_TRACKS_LIMIT)
                status, rows = top.status, top.recordings
        except ValueError:
            # Un MBID que no es un UUID no tiene lectura posible: la fila queda vacía, sin abortar el turno.
            await self._write(capability, claim, STATUS_EMPTY, ())
            return _Outcome.WRITTEN
        return await self._finish(capability, claim, status, rows)

    async def _finish(
        self, capability: str, claim: ClaimedArtist, status: ListenBrainzStatus, rows: Sequence[object]
    ) -> _Outcome:
        if status is ListenBrainzStatus.OK or status is ListenBrainzStatus.NOT_FOUND:
            await self._health.record_success(capability)
            graph_status = STATUS_OK if status is ListenBrainzStatus.OK else STATUS_EMPTY
            await self._write(capability, claim, graph_status, rows)
            return _Outcome.WRITTEN
        if status is ListenBrainzStatus.RATE_LIMITED:
            await self._health.record_failure(capability, ListenBrainzStatus.RATE_LIMITED.value)
            return _Outcome.RATE_LIMITED
        if status in _FAILURE_STATUSES:
            await self._health.record_failure(capability, status.value)
            return _Outcome.FAILED
        # `NO_TOKEN` no es un fallo del servicio: no se anota ni se escribe nada.
        return _Outcome.FAILED

    async def _write(self, capability: str, claim: ClaimedArtist, status: str, rows: Sequence[object]) -> None:
        now = self._clock()
        refresh = LISTENBRAINZ_REFRESH if status == STATUS_OK else LISTENBRAINZ_EMPTY_REFRESH
        due = {
            "next_due_at": now + refresh * (1 + min(max(self._jitter(), 0.0), MAX_DUE_JITTER_FRACTION)),
            "retry_due_at": now + CONSERVED_RETRY,
        }
        if capability == SIMILAR_ARTISTS:
            await self._store.record_similar(claim.artist_key, status, rows, **due)  # type: ignore[arg-type]
        elif capability == ARTIST_TAGS:
            await self._store.record_tags(claim.artist_key, status, rows, **due)  # type: ignore[arg-type]
        else:
            await self._store.record_top_tracks(claim.artist_key, status, rows, **due)  # type: ignore[arg-type]
