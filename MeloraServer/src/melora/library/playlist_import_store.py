"""SQL de la importación de playlists externas (M20 S4, ADR-0032 §4).

Todo filtra por `user_id` en la propia sentencia: una importación ajena es
indistinguible de una inexistente. Nada de lo que se guarda es el token ni la URL
pegada; de la lectura sólo entran en base los metadatos de las pistas.
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from melora.library.playlist_import_notify import (
    notify_import_changed,
    notify_import_pairs,
    notify_imports_of_resolutions,
)
from melora.library.playlist_store import count_live_playlists, lock_playlist_creation
from melora.platform.live_track import lock_live_track_ids
from melora.providers.playlist_import import ImportedTrack, PlaylistImportResult

#: Estados de `match_resolution` que aún pueden cambiar (el índice único parcial de 0042).
_OPEN_RESOLUTION_STATES = "'queued', 'needs_choice', 'transient_failure'"
DEFAULT_PLAYLIST_NAME = "Imported playlist"
_SECONDS_PER_MILLISECOND = 1000

_COUNT_ACTIVE = text(
    "SELECT count(*) FILTER (WHERE state = 'reading') AS reading, count(*) AS unfinished "
    "FROM playlist_import WHERE user_id = :user_id AND state IN ('reading', 'resolving')"
)

_ALREADY_IMPORTED = text(
    "SELECT id, name, imported_at FROM playlist "
    "WHERE user_id = :user_id AND deleted_at IS NULL "
    "AND origin_provider = :provider AND origin_external_id = :external_id "
    "ORDER BY imported_at DESC, id DESC"
)

_INSERT_IMPORT = text(
    "INSERT INTO playlist_import "
    "(id, user_id, origin_provider, origin_external_id, state, download_requested) "
    "VALUES (:id, :user_id, :provider, :external_id, 'reading', :download_requested)"
)

_MARK_FAILED = text(
    "UPDATE playlist_import SET state = 'failed', failure_class = :failure_class, "
    "finished_at = now() WHERE id = :id AND state = 'reading'"
)

_FINISH_READING = text(
    "UPDATE playlist_import SET state = :state, playlist_id = :playlist_id, "
    "source_total = :source_total, skipped_local = :skipped_local, "
    "skipped_episode = :skipped_episode, "
    "finished_at = CASE WHEN :state = 'finished' THEN now() END "
    "WHERE id = :id AND user_id = :user_id AND state = 'reading'"
)

_LOCK_READING_IMPORT = text(
    "SELECT 1 FROM playlist_import "
    "WHERE id = :id AND user_id = :user_id AND state = 'reading' FOR UPDATE"
)

_INSERT_IMPORTED_PLAYLIST = text(
    "INSERT INTO playlist (id, user_id, name, description, origin_provider, "
    "origin_external_id, origin_revision, imported_at) "
    "VALUES (:id, :user_id, :name, :description, :provider, :external_id, :revision, now())"
)

_INSERT_IMPORTED_ITEM = text(
    "INSERT INTO playlist_item (id, playlist_id, track_id, resolution_id, position) "
    "VALUES (:id, :playlist_id, :track_id, :resolution_id, :position)"
)

# Un mapeo ya resuelto por cualquiera: sólo se devuelve el expediente y su pista, nunca de
# quién fue (ADR-0032 §2). Determinista: la elección manual gana, luego el más antiguo.
_RESOLVED_MAPPINGS = text(
    "SELECT DISTINCT ON (source_reference) source_reference, id, track_id "
    "FROM match_resolution "
    "WHERE source_reference = ANY(:references) AND track_id IS NOT NULL "
    "AND state IN ('resolved_auto', 'resolved_manual') "
    "ORDER BY source_reference, (state = 'resolved_manual') DESC, created_at, id"
)

_OWN_OPEN_RESOLUTIONS = text(
    "SELECT source_reference, id FROM match_resolution "
    "WHERE requested_by_user_id = :user_id AND source_reference = ANY(:references) "
    f"AND track_id IS NULL AND state IN ({_OPEN_RESOLUTION_STATES})"
)

_INSERT_QUEUED_RESOLUTION = text(
    "INSERT INTO match_resolution "
    "(id, target_title, target_artists, target_album, target_duration_s, source_reference, "
    " request_kind, requested_by_user_id, state) "
    "VALUES (:id, :title, CAST(:artists AS jsonb), :album, :duration_s, :source_reference, "
    " 'import', :user_id, 'queued')"
)

# Las cifras de D-30 se derivan (ADR-0032 §4): filas de la playlist + estado de su expediente
# + ítems del lote. `already_on_server` = con pista disponible y sin ítem en el lote del trabajo.
_IMPORT_SELECT = (
    "SELECT pi.id, pi.state, pi.failure_class, pi.origin_provider, pi.origin_external_id, "
    "pi.playlist_id, p.name, pi.download_requested, pi.bulk_id, pi.source_total, "
    "pi.skipped_local, pi.skipped_episode, pi.created_at, pi.finished_at, "
    "COALESCE(c.matched, 0) AS matched, COALESCE(c.pending, 0) AS pending, "
    "COALESCE(c.needs_pick, 0) AS needs_pick, COALESCE(c.not_found, 0) AS not_found, "
    "COALESCE(c.on_server, 0) AS already_on_server, "
    "COALESCE(b.downloaded, 0) AS downloaded, COALESCE(b.failed, 0) AS download_failed "
    "FROM playlist_import pi LEFT JOIN playlist p ON p.id = pi.playlist_id "
    "LEFT JOIN LATERAL ("
    " SELECT count(*) FILTER (WHERE i.track_id IS NOT NULL) AS matched, "
    " count(*) FILTER (WHERE i.track_id IS NULL "
    "   AND r.state IN ('queued', 'transient_failure')) AS pending, "
    " count(*) FILTER (WHERE i.track_id IS NULL AND r.state = 'needs_choice') AS needs_pick, "
    " count(*) FILTER (WHERE i.track_id IS NULL "
    "   AND r.state NOT IN ('queued', 'transient_failure', 'needs_choice')) AS not_found, "
    " count(*) FILTER (WHERE i.track_id IS NOT NULL "
    "   AND EXISTS (SELECT 1 FROM track_asset ta JOIN audio_asset a ON a.id = ta.asset_id "
    "               WHERE ta.track_id = i.track_id AND a.state = 'available') "
    "   AND NOT EXISTS (SELECT 1 FROM bulk_download_item bi "
    "                   WHERE bi.bulk_id = pi.bulk_id AND bi.track_id = i.track_id)) AS on_server "
    " FROM playlist_item i LEFT JOIN match_resolution r ON r.id = i.resolution_id "
    " WHERE i.playlist_id = pi.playlist_id) c ON true "
    "LEFT JOIN LATERAL ("
    " SELECT count(*) FILTER (WHERE state = 'fulfilled') AS downloaded, "
    " count(*) FILTER (WHERE state = 'failed') AS failed "
    " FROM bulk_download_item WHERE bulk_id = pi.bulk_id) b ON true "
)

_GET_IMPORT = text(_IMPORT_SELECT + "WHERE pi.id = :id AND pi.user_id = :user_id")

_LIST_IMPORTS = text(
    _IMPORT_SELECT
    + "WHERE pi.user_id = :user_id AND pi.created_at > now() - make_interval(days => :days) "
    "AND (NOT :active_only OR pi.state IN ('reading', 'resolving')) "
    "ORDER BY pi.created_at DESC, pi.id DESC"
)


@dataclass(frozen=True, slots=True)
class AlreadyImported:
    playlist_id: uuid.UUID
    name: str
    imported_at: datetime


@dataclass(frozen=True, slots=True)
class ActiveCounts:
    reading: int
    unfinished: int


@dataclass(frozen=True, slots=True)
class ImportCounts:
    matched: int
    already_on_server: int
    downloaded: int
    pending: int
    needs_pick: int
    not_found: int
    download_failed: int


@dataclass(frozen=True, slots=True)
class ImportRecord:
    id: uuid.UUID
    state: str
    failure_class: str | None
    origin_provider: str
    origin_external_id: str
    playlist_id: uuid.UUID | None
    playlist_name: str | None
    download_requested: bool
    bulk_id: uuid.UUID | None
    source_total: int | None
    skipped_local: int
    skipped_episode: int
    created_at: datetime
    finished_at: datetime | None
    counts: ImportCounts


class ReadingNoLongerPendingError(Exception):
    """La importación dejó de estar en `reading` mientras se leía (borrada o ya cerrada)."""


class PlaylistLimitReachedError(Exception):
    """El usuario llegó al tope de playlists antes de crear la copia."""


def _record_of(row) -> ImportRecord:
    return ImportRecord(
        id=row.id,
        state=row.state,
        failure_class=row.failure_class,
        origin_provider=row.origin_provider,
        origin_external_id=row.origin_external_id,
        playlist_id=row.playlist_id,
        playlist_name=row.name,
        download_requested=row.download_requested,
        bulk_id=row.bulk_id,
        source_total=row.source_total,
        skipped_local=row.skipped_local,
        skipped_episode=row.skipped_episode,
        created_at=row.created_at,
        finished_at=row.finished_at,
        counts=ImportCounts(
            matched=row.matched,
            already_on_server=row.already_on_server,
            downloaded=row.downloaded,
            pending=row.pending,
            needs_pick=row.needs_pick,
            not_found=row.not_found,
            download_failed=row.download_failed,
        ),
    )


_GET_READING_IMPORT = text(
    "SELECT user_id, origin_external_id FROM playlist_import WHERE id = :id AND state = 'reading'"
)


async def get_reading_import(
    connection: AsyncConnection, import_id: uuid.UUID
) -> tuple[uuid.UUID, str] | None:
    """(dueño, id de origen) de una importación pendiente de leer; para el runner, no para rutas."""
    row = (await connection.execute(_GET_READING_IMPORT, {"id": import_id})).first()
    return None if row is None else (row.user_id, row.origin_external_id)


async def count_active_imports(connection: AsyncConnection, user_id: uuid.UUID) -> ActiveCounts:
    row = (await connection.execute(_COUNT_ACTIVE, {"user_id": user_id})).one()
    return ActiveCounts(reading=int(row.reading), unfinished=int(row.unfinished))


async def find_already_imported(
    connection: AsyncConnection, user_id: uuid.UUID, provider: str, external_id: str
) -> list[AlreadyImported]:
    """Playlists vivas del propio usuario con el mismo origen (D-282.3); nunca las de otros."""
    result = await connection.execute(
        _ALREADY_IMPORTED,
        {"user_id": user_id, "provider": provider, "external_id": external_id},
    )
    return [AlreadyImported(row.id, row.name, row.imported_at) for row in result]


async def insert_reading_import(
    connection: AsyncConnection,
    *,
    user_id: uuid.UUID,
    provider: str,
    external_id: str,
    download_requested: bool,
) -> uuid.UUID:
    import_id = uuid.uuid4()
    await connection.execute(
        _INSERT_IMPORT,
        {
            "id": import_id,
            "user_id": user_id,
            "provider": provider,
            "external_id": external_id,
            "download_requested": download_requested,
        },
    )
    await notify_import_changed(connection, import_id)
    return import_id


async def mark_import_failed(
    connection: AsyncConnection, import_id: uuid.UUID, failure_class: str
) -> None:
    await connection.execute(_MARK_FAILED, {"id": import_id, "failure_class": failure_class})
    await notify_import_changed(connection, import_id)


async def get_import(
    connection: AsyncConnection, user_id: uuid.UUID, import_id: uuid.UUID
) -> ImportRecord | None:
    row = (
        await connection.execute(_GET_IMPORT, {"id": import_id, "user_id": user_id})
    ).first()
    return None if row is None else _record_of(row)


async def list_imports(
    connection: AsyncConnection, user_id: uuid.UUID, *, active_only: bool, days: int
) -> list[ImportRecord]:
    result = await connection.execute(
        _LIST_IMPORTS, {"user_id": user_id, "active_only": active_only, "days": days}
    )
    return [_record_of(row) for row in result]


def _target_duration_s(track: ImportedTrack) -> int | None:
    if track.duration_ms is None:
        return None
    return round(track.duration_ms / _SECONDS_PER_MILLISECOND)


async def _resolution_per_source(
    connection: AsyncConnection, user_id: uuid.UUID, tracks: tuple[ImportedTrack, ...]
) -> dict[str, tuple[uuid.UUID, uuid.UUID | None]]:
    """Para cada `source_uri`: (expediente, pista o None), creando los que falten.

    Orden de preferencia (ADR-0032 §2): mapeo ya resuelto de cualquiera; expediente abierto
    del propio usuario; expediente nuevo `queued`.
    """
    references = list(dict.fromkeys(track.source_uri for track in tracks))
    found: dict[str, tuple[uuid.UUID, uuid.UUID | None]] = {}
    for row in await connection.execute(_RESOLVED_MAPPINGS, {"references": references}):
        found[row.source_reference] = (row.id, row.track_id)
    missing = [reference for reference in references if reference not in found]
    if missing:
        for row in await connection.execute(
            _OWN_OPEN_RESOLUTIONS, {"user_id": user_id, "references": missing}
        ):
            found[row.source_reference] = (row.id, None)
    first_of = {track.source_uri: track for track in reversed(tracks)}
    new_rows = []
    for reference in references:
        if reference in found:
            continue
        track = first_of[reference]
        resolution_id = uuid.uuid4()
        found[reference] = (resolution_id, None)
        new_rows.append(
            {
                "id": resolution_id,
                "title": track.title,
                "artists": json.dumps(list(track.artists)),
                "album": track.album,
                "duration_s": _target_duration_s(track),
                "source_reference": reference,
                "user_id": user_id,
            }
        )
    if new_rows:
        await connection.execute(_INSERT_QUEUED_RESOLUTION, new_rows)
    return found


async def create_imported_playlist(
    connection: AsyncConnection,
    *,
    import_id: uuid.UUID,
    user_id: uuid.UUID,
    result: PlaylistImportResult,
    max_playlists: int,
) -> uuid.UUID:
    """Crea playlist, filas y cierra la lectura en la transacción actual (spec §2.3).

    `result` ya está entera en memoria: si algo de aquí falla, la transacción del llamante
    se deshace y no queda ni playlist ni expediente. Devuelve el id de la playlist.
    """
    await lock_playlist_creation(connection, user_id)
    locked = await connection.execute(_LOCK_READING_IMPORT, {"id": import_id, "user_id": user_id})
    if locked.first() is None:
        raise ReadingNoLongerPendingError
    if await count_live_playlists(connection, user_id) >= max_playlists:
        raise PlaylistLimitReachedError

    per_source = await _resolution_per_source(connection, user_id, result.tracks)
    playlist_id = uuid.uuid4()
    await connection.execute(
        _INSERT_IMPORTED_PLAYLIST,
        {
            "id": playlist_id,
            "user_id": user_id,
            "name": result.name.strip() or DEFAULT_PLAYLIST_NAME,
            "description": result.description,
            "provider": result.source,
            "external_id": result.source_id,
            "revision": result.revision_id,
        },
    )
    # M24d §4.6: el mapeo puede apuntar a una pista fusionada; se resuelve con bloqueo, en esta transacción.
    live_ids = await lock_live_track_ids(
        connection, {track_id for _, track_id in per_source.values() if track_id is not None}
    )
    item_rows = []
    for position, track in enumerate(result.tracks):
        resolution_id, track_id = per_source[track.source_uri]
        if track_id is not None:
            track_id = live_ids[track_id]
        item_rows.append(
            {
                "id": uuid.uuid4(),
                "playlist_id": playlist_id,
                "track_id": track_id,
                "resolution_id": resolution_id,
                "position": position,
            }
        )
    if item_rows:
        await connection.execute(_INSERT_IMPORTED_ITEM, item_rows)
    has_open_rows = any(row["track_id"] is None for row in item_rows)
    await connection.execute(
        _FINISH_READING,
        {
            "id": import_id,
            "user_id": user_id,
            "state": "resolving" if has_open_rows else "finished",
            "playlist_id": playlist_id,
            "source_total": result.declared_total,
            "skipped_local": result.skipped_local,
            "skipped_episode": result.skipped_episode,
        },
    )
    await notify_import_changed(connection, import_id)
    return playlist_id


# --- Runner de fondo (M20 S5a, spec §2.4 y [DM-11]) -------------------------------------

#: Una importación que sigue `reading` sin que nadie la lea desde antes del arranque del runner.
INTERRUPTED_FAILURE_CLASS = "interrupted"

_INTERRUPT_STALE_READINGS = text(
    "UPDATE playlist_import SET state = 'failed', failure_class = :failure_class, "
    "finished_at = now() WHERE state = 'reading' AND created_at < :cutoff RETURNING user_id, id"
)

_LIST_READING_IMPORTS = text(
    "SELECT DISTINCT ON (user_id) id FROM playlist_import WHERE state = 'reading' "
    "ORDER BY user_id, created_at, id"
)

# Sólo expedientes con alguna fila aún vacía de una importación en curso: el `EXISTS` deja
# fuera huérfanos (playlist borrada) y filas ya rellenas por otro camino.
_LIST_DUE_RESOLUTIONS = text(
    "SELECT id, user_id FROM ("
    " SELECT r.id, r.requested_by_user_id AS user_id, r.created_at, "
    "  row_number() OVER (PARTITION BY r.requested_by_user_id ORDER BY r.created_at, r.id) AS n "
    " FROM match_resolution r "
    " WHERE r.track_id IS NULL AND r.request_kind = 'import' "
    "  AND (r.state = 'queued' OR (r.state = 'transient_failure' AND r.updated_at < :retry_before)) "
    "  AND EXISTS (SELECT 1 FROM playlist_item i JOIN playlist_import pi "
    "              ON pi.playlist_id = i.playlist_id "
    "              WHERE i.resolution_id = r.id AND i.track_id IS NULL AND pi.state = 'resolving')"
    ") due WHERE n <= :per_user_limit ORDER BY n, created_at, id"
)

# Un fallo transitorio que lleva más de la ventana sin resolverse deja de reintentarse y pasa a
# `expired` («Not found» en la fila): sin esto la importación no podría cerrarse nunca.
_EXPIRE_STALE_TRANSIENT = text(
    "UPDATE match_resolution SET state = 'expired', failure_kind = NULL, updated_at = now() "
    "WHERE track_id IS NULL AND request_kind = 'import' AND state = 'transient_failure' "
    "AND created_at < :give_up_before RETURNING id"
)

# Aparta un expediente que falla de forma inesperada: `transient_failure` ya tiene reintento
# cada 10 min y caducidad (§9.8), y `updated_at = now()` lo saca del primer puesto de la cola.
_PARK_RESOLUTION = text(
    "UPDATE match_resolution SET state = 'transient_failure', failure_kind = :failure_kind, "
    "updated_at = now() WHERE id = :id AND track_id IS NULL AND request_kind = 'import' "
    "AND state IN ('queued', 'transient_failure')"
)

_FINISH_IDLE_IMPORTS = text(
    "UPDATE playlist_import pi SET state = 'finished', finished_at = now() "
    "WHERE pi.state = 'resolving' AND NOT EXISTS ("
    " SELECT 1 FROM playlist_item i JOIN match_resolution r ON r.id = i.resolution_id "
    " WHERE i.playlist_id = pi.playlist_id AND i.track_id IS NULL "
    "  AND r.state IN ('queued', 'transient_failure')) RETURNING pi.user_id, pi.id"
)

_PURGE_OLD_IMPORTS = text(
    "DELETE FROM playlist_import WHERE state IN ('finished', 'failed') AND finished_at < :cutoff"
)


@dataclass(frozen=True, slots=True)
class DueResolution:
    resolution_id: uuid.UUID
    user_id: uuid.UUID


async def interrupt_stale_readings(connection: AsyncConnection, cutoff: datetime) -> int:
    """`reading` anteriores al arranque del runner => `failed/interrupted` (ADR-0032 §4 punto 4)."""
    result = await connection.execute(
        _INTERRUPT_STALE_READINGS,
        {"failure_class": INTERRUPTED_FAILURE_CLASS, "cutoff": cutoff},
    )
    interrupted = result.all()
    await notify_import_pairs(connection, [(row.user_id, row.id) for row in interrupted])
    return len(interrupted)


async def list_reading_import_ids(connection: AsyncConnection) -> list[uuid.UUID]:
    """La `reading` más antigua de cada usuario (de una en una por usuario)."""
    rows = await connection.execute(_LIST_READING_IMPORTS)
    return [row.id for row in rows]


async def list_due_resolutions(
    connection: AsyncConnection, *, retry_before: datetime, per_user_limit: int
) -> list[DueResolution]:
    """Expedientes a resolver: hasta `per_user_limit` por usuario, intercalados por posición."""
    rows = await connection.execute(
        _LIST_DUE_RESOLUTIONS, {"retry_before": retry_before, "per_user_limit": per_user_limit}
    )
    return [DueResolution(resolution_id=row.id, user_id=row.user_id) for row in rows]


async def expire_stale_transient(connection: AsyncConnection, give_up_before: datetime) -> int:
    expired = (
        await connection.execute(_EXPIRE_STALE_TRANSIENT, {"give_up_before": give_up_before})
    ).all()
    await notify_imports_of_resolutions(connection, [row.id for row in expired])
    return len(expired)


async def park_resolution_as_transient(
    connection: AsyncConnection, resolution_id: uuid.UUID, failure_kind: str
) -> None:
    await connection.execute(_PARK_RESOLUTION, {"id": resolution_id, "failure_kind": failure_kind})


async def finish_idle_imports(connection: AsyncConnection) -> int:
    """`resolving` sin filas pendientes (`queued`/`transient_failure`) => `finished`."""
    finished = (await connection.execute(_FINISH_IDLE_IMPORTS)).all()
    await notify_import_pairs(connection, [(row.user_id, row.id) for row in finished])
    return len(finished)


async def purge_old_imports(connection: AsyncConnection, cutoff: datetime) -> int:
    """[DM-11] Sólo trabajos terminados o fallidos; la playlist y sus filas no se tocan."""
    return (await connection.execute(_PURGE_OLD_IMPORTS, {"cutoff": cutoff})).rowcount


# --- Relectura de los avisos de `melora_imports` (M20 S6) -------------------------------

_READ_IMPORT_STATES = text(
    "SELECT id, user_id, playlist_id, state FROM playlist_import WHERE (user_id, id) IN ("
    " SELECT p.user_id, p.import_id FROM "
    " unnest(CAST(:user_ids AS uuid[]), CAST(:import_ids AS uuid[])) AS p(user_id, import_id))"
)


@dataclass(frozen=True, slots=True)
class ImportStateRow:
    import_id: uuid.UUID
    user_id: uuid.UUID
    playlist_id: uuid.UUID | None
    state: str


async def read_import_states(
    connection: AsyncConnection, pairs: list[tuple[uuid.UUID, uuid.UUID]]
) -> list[ImportStateRow]:
    """Estado actual de los pares `(user_id, import_id)` que existan **con ese dueño**.

    El aviso de `NOTIFY` no está autenticado: un par inventado, o con el dueño cambiado, no
    devuelve fila y por tanto no se entrega a nadie.
    """
    if not pairs:
        return []
    rows = await connection.execute(
        _READ_IMPORT_STATES,
        {
            "user_ids": [str(user_id) for user_id, _ in pairs],
            "import_ids": [str(import_id) for _, import_id in pairs],
        },
    )
    return [
        ImportStateRow(
            import_id=row.id, user_id=row.user_id, playlist_id=row.playlist_id, state=row.state
        )
        for row in rows
    ]


async def open_track_resolution(
    connection: AsyncConnection, user_id: uuid.UUID, track: ImportedTrack
) -> tuple[uuid.UUID, uuid.UUID | None]:
    """Enlace de canción (S8): el expediente abierto propio de una pista, creándolo si falta.

    Mismo orden de preferencia que `_resolution_per_source`. Devuelve `(expediente, pista)`, con
    pista sólo si ya había un mapeo resuelto.
    """
    found = await _resolution_per_source(connection, user_id, (track,))
    return found[track.source_uri]
