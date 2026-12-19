"""Lector de ListenBrainz y MusicBrainz para el grafo compartido, parte por artista.

En un turno reclama de una en una las filas `graph_artist` de ListenBrainz pendientes o vencidas, sólo para las
capacidades que `GraphProviderAccess.fetchable` permite, pide al adaptador, escribe con el escritor del grafo y
anota la salud por capacidad. No usa ningún vínculo de usuario: la demanda ya es compartida.

El token de instancia llega como parámetro de cada turno; no se guarda ni se escribe en ningún log.
"""

from __future__ import annotations

import logging
import random
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import Enum
from typing import Protocol

from sqlalchemy.exc import DataError, DBAPIError

from melora.listenbrainz.graph_writer import (
    CONSERVED_RETRY,
    LISTENBRAINZ_EMPTY_REFRESH,
    LISTENBRAINZ_REFRESH,
    SIMILAR,
    SOURCE_MUSICBRAINZ_RECORDING,
    STATUS_EMPTY,
    STATUS_OK,
    TAGS,
    TOP_TRACKS,
    ClaimedArtist,
    ClaimedTag,
    duration_row,
    tag_track_rows,
)
from melora.personalization.graph_provider_access import (
    ARTIST_TAGS,
    ARTIST_TOP_TRACKS,
    LISTENBRAINZ,
    SIMILAR_ARTISTS,
    TAG_TRACKS,
    TRACK_DURATION,
    GraphProviderAccess,
)
from melora.providers.listenbrainz import (
    ArtistTag,
    ArtistTagsResult,
    ListenBrainzStatus,
    RecordingLengthResult,
    RecordingMetadata,
    RecordingMetadataResult,
    SimilarArtist,
    SimilarArtistsResult,
    TagRecordingsResult,
    TopRecording,
    TopRecordingsResult,
)

logger = logging.getLogger(__name__)

#: Las grabaciones top que se guardan por artista.
TOP_TRACKS_LIMIT = 50
#: Plazo de arrendamiento de una fila reclamada: si la petición falla o el proceso cae, vuelve a estar pendiente.
CLAIM_LEASE = timedelta(hours=1)
MAX_DUE_JITTER_FRACTION = 0.10
#: Filas por turno como máximo.
TURN_ROW_LIMIT = 20
#: Grabaciones que se piden por etiqueta.
TAG_RECORDINGS_COUNT = 100
#: Etiquetas por turno: cada una cuesta dos peticiones o más.
TAG_TURN_ROW_LIMIT = 3
#: Búsquedas de duración en MusicBrainz por turno, para las grabaciones sin `length` en ListenBrainz.
MAX_LENGTH_LOOKUPS_PER_TURN = 5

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


#: Fallos que dependen de la fila y no del servicio: el resto de filas puede leerse con normalidad.
_ROW_FAILURE_STATUSES = frozenset({ListenBrainzStatus.MALFORMED, ListenBrainzStatus.TOO_LARGE})


class _Outcome(Enum):
    WRITTEN = "written"
    RATE_LIMITED = "rate_limited"
    FAILED = "failed"
    ROW_FAILED = "row_failed"
    #: La fila cambió de MBID (o desapareció) mientras se leía: el resultado no es suyo y no se guarda.
    DISCARDED = "discarded"


#: SQLSTATE que producen los datos externos: byte inválido o NUL, carácter no traducible, fuera de rango y cadena
#: demasiado larga. Otro de la clase 22 (22P02, 22008...) sería un fallo de programación y debe verse.
_EXTERNAL_DATA_SQLSTATES = frozenset({"22021", "22P05", "22003", "22001"})
#: Etiqueta del registro cuando el `DataError` llega sin SQLSTATE (lo lanza el adaptador en el cliente).
_NO_SQLSTATE = "none"


def _external_data_sqlstate(error: DBAPIError) -> str | None:
    """El SQLSTATE de un error de la base causado por datos externos, o `None` si no lo es. El adaptador asyncpg
    no traduce estos fallos a `DataError`: llegan como un `DBAPIError` genérico, así que se mira el SQLSTATE del
    error original; un `DataError` sin SQLSTATE es un rechazo del propio adaptador.
    """
    sqlstate = str(getattr(error.orig, "sqlstate", None) or getattr(error.orig, "pgcode", None) or "").upper()
    if sqlstate in _EXTERNAL_DATA_SQLSTATES:
        return sqlstate
    if not sqlstate and isinstance(error, DataError):
        return _NO_SQLSTATE
    return None


def _is_mbid(raw: str) -> bool:
    try:
        uuid.UUID(raw.strip())
    except ValueError:
        return False
    return True


class ListenBrainzReaderProvider(Protocol):
    async def similar_artists(self, artist_mbid: str) -> SimilarArtistsResult: ...

    async def top_recordings(
        self, artist_mbid: str, *, token: str | None, limit: int
    ) -> TopRecordingsResult: ...

    async def artist_tags(self, artist_mbid: str) -> ArtistTagsResult: ...


class ListenBrainzReaderStore(Protocol):
    async def claim(self, kind: str, *, lease: timedelta) -> ClaimedArtist | None: ...

    async def defer(self, kind: str, artist_key: str, *, mbid: str, lease: timedelta) -> None: ...

    async def record_similar(
        self,
        artist_key: str,
        status: str,
        artists: Sequence[SimilarArtist],
        *,
        mbid: str,
        next_due_at: datetime,
        retry_due_at: datetime,
    ) -> bool: ...

    async def record_tags(
        self,
        artist_key: str,
        status: str,
        tags: Sequence[ArtistTag],
        *,
        mbid: str,
        next_due_at: datetime,
        retry_due_at: datetime,
    ) -> bool: ...

    async def record_top_tracks(
        self,
        artist_key: str,
        status: str,
        recordings: Sequence[TopRecording],
        *,
        mbid: str,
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
        attempts = 0
        while capabilities and attempts < max_rows:
            progressed = False
            for capability, kind in list(capabilities):
                if attempts >= max_rows:
                    break
                claim = await self._store.claim(kind, lease=CLAIM_LEASE)
                if claim is None:
                    capabilities.remove((capability, kind))
                    continue
                outcome = await self._read(capability, claim, token)
                if outcome is _Outcome.RATE_LIMITED:
                    return ReaderTurn(written, capability)
                if outcome is _Outcome.FAILED:
                    # Una capacidad que falla por el servicio no se vuelve a pedir en este turno.
                    capabilities.remove((capability, kind))
                    continue
                attempts += 1
                if outcome is _Outcome.WRITTEN:
                    written += 1
                progressed = True
            if not progressed:
                break
        return ReaderTurn(written)

    async def _read(self, capability: str, claim: ClaimedArtist, token: str | None) -> _Outcome:
        if not _is_mbid(claim.mbid):
            # Un MBID que no es un UUID no tiene lectura posible: la fila queda vacía, sin abortar el turno.
            if not await self._write(capability, claim, STATUS_EMPTY, ()):
                return _Outcome.DISCARDED
            return _Outcome.WRITTEN
        # El adaptador devuelve MALFORMED sin lanzar; un `ValueError` aquí sería un error de programación y debe verse.
        if capability == SIMILAR_ARTISTS:
            similar = await self._provider.similar_artists(claim.mbid)
            status, rows = similar.status, similar.artists
        elif capability == ARTIST_TAGS:
            tags = await self._provider.artist_tags(claim.mbid)
            status, rows = tags.status, tags.tags
        else:
            top = await self._provider.top_recordings(claim.mbid, token=token, limit=TOP_TRACKS_LIMIT)
            status, rows = top.status, top.recordings
        return await self._finish(capability, claim, status, rows)

    async def _finish(
        self, capability: str, claim: ClaimedArtist, status: ListenBrainzStatus, rows: Sequence[object]
    ) -> _Outcome:
        if status is ListenBrainzStatus.OK or status is ListenBrainzStatus.NOT_FOUND:
            graph_status = STATUS_OK if status is ListenBrainzStatus.OK else STATUS_EMPTY
            try:
                written = await self._write(capability, claim, graph_status, rows)
            except DBAPIError as error:
                sqlstate = _external_data_sqlstate(error)
                if sqlstate is None:
                    raise
                # La base rechazó un valor que los parsers no saneron: es un fallo de esta fila, no del servicio.
                logger.warning("listenbrainz.write_data_error capability=%s sqlstate=%s", capability, sqlstate)
                return await self._fail_row(capability, claim, ListenBrainzStatus.MALFORMED)
            if not written:
                # Sin éxito ni fallo de salud: lo leído pertenecía a otro MBID y no se guardó.
                return _Outcome.DISCARDED
            await self._health.record_success(capability)
            return _Outcome.WRITTEN
        if status is ListenBrainzStatus.RATE_LIMITED:
            await self._health.record_failure(capability, ListenBrainzStatus.RATE_LIMITED.value)
            return _Outcome.RATE_LIMITED
        if status in _ROW_FAILURE_STATUSES:
            return await self._fail_row(capability, claim, status)
        if status in _FAILURE_STATUSES:
            await self._health.record_failure(capability, status.value)
            return _Outcome.FAILED
        # `NO_TOKEN` no es un fallo del servicio: no se anota ni se escribe nada.
        return _Outcome.FAILED

    async def _fail_row(self, capability: str, claim: ClaimedArtist, status: ListenBrainzStatus) -> _Outcome:
        """El fallo es de esta fila, no del servicio: se aparta un día para que el turno siguiente no la
        reclame primero y tape a las demás.
        """
        await self._health.record_failure(capability, status.value)
        await self._store.defer(
            dict(_KIND_BY_CAPABILITY)[capability], claim.artist_key, mbid=claim.mbid, lease=CONSERVED_RETRY
        )
        return _Outcome.ROW_FAILED

    async def _write(
        self, capability: str, claim: ClaimedArtist, status: str, rows: Sequence[object]
    ) -> bool:
        """`False`: el almacén no escribió porque la fila ya no tiene el MBID reclamado."""
        now = self._clock()
        refresh = LISTENBRAINZ_REFRESH if status == STATUS_OK else LISTENBRAINZ_EMPTY_REFRESH
        due = {
            "mbid": claim.mbid,
            "next_due_at": now + refresh * (1 + min(max(self._jitter(), 0.0), MAX_DUE_JITTER_FRACTION)),
            "retry_due_at": now + CONSERVED_RETRY,
        }
        if capability == SIMILAR_ARTISTS:
            return await self._store.record_similar(claim.artist_key, status, rows, **due)  # type: ignore[arg-type]
        if capability == ARTIST_TAGS:
            return await self._store.record_tags(claim.artist_key, status, rows, **due)  # type: ignore[arg-type]
        return await self._store.record_top_tracks(claim.artist_key, status, rows, **due)  # type: ignore[arg-type]


class ListenBrainzTagProvider(Protocol):
    async def tag_recordings(self, tag: str, *, count: int) -> TagRecordingsResult: ...

    async def recording_metadata(self, recording_mbids: list[str]) -> RecordingMetadataResult: ...

    async def recording_length(self, recording_mbid: str) -> RecordingLengthResult: ...


class ListenBrainzTagStore(Protocol):
    async def claim_tag(self, *, lease: timedelta) -> ClaimedTag | None: ...

    async def defer_tag(self, tag_key: str, *, lease: timedelta) -> None: ...

    async def record_tag_tracks(
        self,
        tag_key: str,
        status: str,
        recordings: Sequence[RecordingMetadata],
        extra_durations: Sequence[dict[str, object]],
        *,
        next_due_at: datetime,
        retry_due_at: datetime,
    ) -> bool: ...


class ListenBrainzTagReader:
    """Parte por etiqueta: grabaciones de cada etiqueta pendiente, con título, artista y duración."""

    def __init__(
        self,
        *,
        provider: ListenBrainzTagProvider,
        store: ListenBrainzTagStore,
        health: ListenBrainzHealthStore,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        jitter: Callable[[], float] = lambda: random.uniform(0.0, MAX_DUE_JITTER_FRACTION),
    ) -> None:
        self._provider = provider
        self._store = store
        self._health = health
        self._clock = clock
        self._jitter = jitter

    async def run_turn(self, access: GraphProviderAccess, *, max_rows: int = TAG_TURN_ROW_LIMIT) -> ReaderTurn:
        if LISTENBRAINZ not in access.fetchable.get(TAG_TRACKS, ()):
            return ReaderTurn(0)
        can_look_up_length = LISTENBRAINZ in access.fetchable.get(TRACK_DURATION, ())
        lookups_left = MAX_LENGTH_LOOKUPS_PER_TURN if can_look_up_length else 0
        written = 0
        attempts = 0
        while attempts < max_rows:
            claim = await self._store.claim_tag(lease=CLAIM_LEASE)
            if claim is None:
                break
            outcome, lookups_left, limited = await self._read(claim, lookups_left)
            if outcome is _Outcome.WRITTEN:
                written += 1
            if limited is not None:
                return ReaderTurn(written, limited)
            if outcome is _Outcome.FAILED:
                break
            attempts += 1
        return ReaderTurn(written)

    async def _read(self, claim: ClaimedTag, lookups_left: int) -> tuple[_Outcome, int, str | None]:
        """Resultado, búsquedas de duración que quedan y la capacidad limitada, si alguna."""
        if not claim.tag_name.strip():
            # Un nombre vacío no tiene lectura posible: la fila queda vacía, sin abortar el turno.
            await self._write(claim, STATUS_EMPTY, (), ())
            return _Outcome.WRITTEN, lookups_left, None
        listed = await self._provider.tag_recordings(claim.tag_name, count=TAG_RECORDINGS_COUNT)
        if listed.status is ListenBrainzStatus.NOT_FOUND:
            await self._write(claim, STATUS_EMPTY, (), ())
            await self._health.record_success(TAG_TRACKS)
            return _Outcome.WRITTEN, lookups_left, None
        if listed.status is not ListenBrainzStatus.OK:
            return await self._fail(claim, TAG_TRACKS, listed.status, lookups_left)

        mbids = [recording.recording_mbid for recording in listed.recordings]
        described = await self._provider.recording_metadata(mbids)
        if described.status is not ListenBrainzStatus.OK and described.status is not ListenBrainzStatus.NOT_FOUND:
            return await self._fail(claim, TAG_TRACKS, described.status, lookups_left)
        position = {mbid: index for index, mbid in enumerate(mbids)}
        ordered = sorted(described.recordings, key=lambda item: position.get(item.recording_mbid, len(position)))
        tracks, durations = tag_track_rows(ordered)
        if not tracks:
            await self._write(claim, STATUS_EMPTY, (), ())
            await self._health.record_success(TAG_TRACKS)
            return _Outcome.WRITTEN, lookups_left, None

        known = {(row["artist_key"], row["title_key"]) for row in durations}
        missing = [track for track in tracks if (track["artist_key"], track["title_key"]) not in known]
        extra, lookups_left, limited, lengths_read = await self._look_up_lengths(missing, lookups_left)
        try:
            await self._write(claim, STATUS_OK, ordered, extra)
        except DBAPIError as error:
            sqlstate = _external_data_sqlstate(error)
            if sqlstate is None:
                raise
            # La base rechazó un valor que los parsers no saneron: es un fallo de esta etiqueta.
            logger.warning("listenbrainz.write_data_error capability=%s sqlstate=%s", TAG_TRACKS, sqlstate)
            return await self._fail(claim, TAG_TRACKS, ListenBrainzStatus.MALFORMED, lookups_left)
        # La salud se anota sólo cuando lo leído ya está escrito.
        await self._health.record_success(TAG_TRACKS)
        if lengths_read:
            await self._health.record_success(TRACK_DURATION)
        return _Outcome.WRITTEN, lookups_left, limited

    async def _look_up_lengths(
        self, missing: Sequence[dict[str, object]], lookups_left: int
    ) -> tuple[list[dict[str, object]], int, str | None, bool]:
        """Duraciones halladas, búsquedas que quedan, capacidad limitada y si alguna búsqueda tuvo éxito."""
        extra: list[dict[str, object]] = []
        lengths_read = False
        for track in missing:
            if lookups_left <= 0:
                break
            lookups_left -= 1
            result = await self._provider.recording_length(str(track["external_id"]))
            if result.status is ListenBrainzStatus.OK or result.status is ListenBrainzStatus.NOT_FOUND:
                lengths_read = True
                if result.length_ms is not None:
                    extra.append(
                        duration_row(
                            str(track["artist_key"]),
                            str(track["title_key"]),
                            result.length_ms,
                            SOURCE_MUSICBRAINZ_RECORDING,
                        )
                    )
                continue
            await self._record_failure(TRACK_DURATION, result.status)
            limited = TRACK_DURATION if result.status is ListenBrainzStatus.RATE_LIMITED else None
            return extra, lookups_left, limited, lengths_read
        return extra, lookups_left, None, lengths_read

    async def _fail(
        self, claim: ClaimedTag, capability: str, status: ListenBrainzStatus, lookups_left: int
    ) -> tuple[_Outcome, int, str | None]:
        await self._record_failure(capability, status)
        if status is ListenBrainzStatus.RATE_LIMITED:
            return _Outcome.RATE_LIMITED, lookups_left, capability
        if status in _ROW_FAILURE_STATUSES:
            # El fallo es de esta etiqueta, no del servicio: se aparta un día y el turno sigue con las demás.
            await self._store.defer_tag(claim.tag_key, lease=CONSERVED_RETRY)
            return _Outcome.ROW_FAILED, lookups_left, None
        return _Outcome.FAILED, lookups_left, None

    async def _record_failure(self, capability: str, status: ListenBrainzStatus) -> None:
        # `NO_TOKEN` no es un fallo del servicio: no se anota.
        if status is ListenBrainzStatus.RATE_LIMITED or status in _FAILURE_STATUSES:
            await self._health.record_failure(capability, status.value)

    async def _write(
        self,
        claim: ClaimedTag,
        status: str,
        recordings: Sequence[RecordingMetadata],
        extra_durations: Sequence[dict[str, object]],
    ) -> None:
        now = self._clock()
        refresh = LISTENBRAINZ_REFRESH if status == STATUS_OK else LISTENBRAINZ_EMPTY_REFRESH
        await self._store.record_tag_tracks(
            claim.tag_key,
            status,
            recordings,
            extra_durations,
            next_due_at=now + refresh * (1 + min(max(self._jitter(), 0.0), MAX_DUE_JITTER_FRACTION)),
            retry_due_at=now + CONSERVED_RETRY,
        )
