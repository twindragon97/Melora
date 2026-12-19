"""Lectura del estado de los proveedores. Solo el lado API.

No se sondea nada: todo sale de filas que ya existen y que `melora_app` puede leer (0069). Solo
salen clases y marcas de tiempo: ni `failure_reason`, ni ids de job o de importación, ni pistas ni usuarios.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from melora.listenbrainz.state_store import CapabilityHealth, PostgresListenBrainzStateStore

#: Clases de `acquisition_job.failure_class` que son del proveedor. `transient` (red local o reintento
#: automático), `unavailable` suelto (lo recoge el freno `unavailable_streak`), `not_found`,
#: `validation` y `poison` son de la pista y no cuentan.
YOUTUBE_FAILURE_CLASSES = ("upstream_changed", "forbidden", "rate_limited")

#: Clases de `playlist_import.failure_class` que son del proveedor. `unavailable` es «embed o token
#: inalcanzable» (`playlist_import_service.py`); la playlist privada o inexistente es `not_found`.
SPOTIFY_FAILURE_CLASSES = ("provider_changed", "rate_limited", "upstream_timeout", "unavailable")

# `failure_class` también se escribe en los reintentos (estado `queued`, con `next_attempt_at` en el
# futuro), pero ese instante no es el del fallo. Solo el terminal tiene marca honesta (`terminal_at`).
_YOUTUBE_LAST_FAILURE = text(
    "SELECT failure_class, terminal_at FROM acquisition_job "
    "WHERE state = 'failed' AND terminal_at IS NOT NULL AND failure_class = ANY(:classes) "
    "ORDER BY terminal_at DESC LIMIT 1"
)
_YOUTUBE_LAST_SUCCESS = text("SELECT max(terminal_at) FROM acquisition_job WHERE state = 'available'")
_YOUTUBE_BRAKE = text("SELECT brake_level, brake_until, brake_reason FROM acquisition_scheduler WHERE id = 1")
_SPOTIFY_LAST_FAILURE = text(
    "SELECT failure_class, finished_at FROM playlist_import "
    "WHERE state = 'failed' AND finished_at IS NOT NULL AND failure_class = ANY(:classes) "
    "ORDER BY finished_at DESC LIMIT 1"
)
_SPOTIFY_LAST_SUCCESS = text("SELECT max(finished_at) FROM playlist_import WHERE state = 'finished'")
_LASTFM_GATE = text(
    "SELECT stop_reason, stopped_at, rate_limited_until, pro_required_since FROM lastfm_instance_state WHERE id = 1"
)
_LASTFM_LINKS_NEEDING_RECONNECT = text("SELECT count(*) FROM lastfm_link WHERE status = 'auth_error'")
_DATABASE_NOW = text("SELECT now()")

#: Las capacidades que el worker anota en `listenbrainz_instance_state`, en orden fijo para la pantalla.
LISTENBRAINZ_CAPABILITIES = (
    "similar_artists",
    "artist_tags",
    "artist_top_tracks",
    "tag_tracks",
    "track_duration",
)


@dataclass(frozen=True, slots=True)
class LastFailure:
    failure_class: str
    at: datetime


@dataclass(frozen=True, slots=True)
class BrakeReading:
    level: int
    until: datetime | None
    reason: str | None


@dataclass(frozen=True, slots=True)
class LastfmGateReading:
    stop_reason: str | None
    stopped_at: datetime | None
    rate_limited_until: datetime | None
    pro_required_since: datetime | None = None


@dataclass(frozen=True, slots=True)
class ProviderStatusReading:
    youtube_last_failure: LastFailure | None
    youtube_last_success_at: datetime | None
    youtube_brake: BrakeReading | None
    spotify_last_failure: LastFailure | None
    spotify_last_success_at: datetime | None
    lastfm_gate: LastfmGateReading
    lastfm_links_needing_reconnect: int
    listenbrainz_capabilities: tuple[CapabilityHealth, ...] = ()
    #: Hora de la base de datos en el momento de la lectura: la racha de fallos se mide con el mismo reloj que la escribió.
    database_now: datetime | None = None


async def _last_failure(connection: AsyncConnection, query, classes: tuple[str, ...]) -> LastFailure | None:
    row = (await connection.execute(query, {"classes": list(classes)})).first()
    return None if row is None else LastFailure(failure_class=row[0], at=row[1])


async def read_provider_status(engine: AsyncEngine) -> ProviderStatusReading:
    listenbrainz_health = await PostgresListenBrainzStateStore(engine).read()
    async with engine.connect() as connection:
        brake_row = (await connection.execute(_YOUTUBE_BRAKE)).first()
        gate_row = (await connection.execute(_LASTFM_GATE)).first()
        return ProviderStatusReading(
            youtube_last_failure=await _last_failure(connection, _YOUTUBE_LAST_FAILURE, YOUTUBE_FAILURE_CLASSES),
            youtube_last_success_at=(await connection.execute(_YOUTUBE_LAST_SUCCESS)).scalar(),
            youtube_brake=None if brake_row is None else BrakeReading(brake_row[0], brake_row[1], brake_row[2]),
            spotify_last_failure=await _last_failure(connection, _SPOTIFY_LAST_FAILURE, SPOTIFY_FAILURE_CLASSES),
            spotify_last_success_at=(await connection.execute(_SPOTIFY_LAST_SUCCESS)).scalar(),
            lastfm_gate=(
                LastfmGateReading(None, None, None)
                if gate_row is None
                else LastfmGateReading(gate_row[0], gate_row[1], gate_row[2], gate_row[3])
            ),
            lastfm_links_needing_reconnect=int((await connection.execute(_LASTFM_LINKS_NEEDING_RECONNECT)).scalar()),
            listenbrainz_capabilities=tuple(listenbrainz_health.values()),
            database_now=(await connection.execute(_DATABASE_NOW)).scalar(),
        )
