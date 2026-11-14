"""Store de playlists (M9 S2, `0024_playlist`).

Recibe una conexión y deja el `COMMIT` al llamador. Todo se hace por `user_id`
(el de la sesión): una playlist ajena o borrada es `NOT_FOUND`, igual que una
inexistente. Toda mutación de una playlist empieza con `SELECT ... FOR UPDATE`
sobre ella, comprueba la revisión esperada sin escribir si no coincide, y sube
`revision` y `updated_at` en la misma transacción que renumera los ítems. El
orden es un entero denso 0..n-1; `UNIQUE (playlist_id, position)` es diferido,
así que desplazar posiciones dentro de la transacción no choca a mitad.

Este módulo no registra nada: nombre, descripción y pistas son datos privados.
La visibilidad de la pista (D-150) la decide el llamador antes de añadir; aquí
solo se comprueba que exista.
"""

from __future__ import annotations

import logging
import uuid
import zlib

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncConnection

from melora.data.advisory_lock import acquire_playlist_create_lock, is_lock_timeout
from melora.library.models import (
    ActiveImport,
    PlaylistChanges,
    PlaylistDetail,
    PlaylistItemRecord,
    PlaylistOrigin,
    PlaylistSummary,
    SavedFromMix,
    UnresolvedItemRecord,
    UnresolvedItemStatus,
    WriteOutcome,
    WriteStatus,
)
from melora.library.rules import (
    MAX_ITEMS_PER_PLAYLIST,
    MAX_PLAYLISTS_PER_USER,
    can_add_item,
    can_create_playlist,
    is_valid_move_target,
)
from melora.platform.errors import DatabaseUnavailableError
from melora.platform.live_track import lock_live_track_id

logger = logging.getLogger(__name__)

_LOCK_PLAYLIST = text(
    "SELECT revision FROM playlist "
    "WHERE id = :playlist_id AND user_id = :user_id AND deleted_at IS NULL "
    "FOR UPDATE"
)

# Serializa las altas de un mismo usuario (clave 7 del registro de advisory
# locks) para que el tope de playlists no se salte con dos peticiones a la vez,
# sin bloquear la fila de `app_user`.
_CREATE_LOCK_TIMEOUT_MS = 5000

# Espera máxima del `FOR SHARE` de la lectura del detalle.
_READ_LOCK_TIMEOUT_MS = 5000


def _create_lock_objid(user_id: uuid.UUID) -> int:
    """CRC32 del `user_id` como `int4` con signo; ver `advisory-lock-keys.md`."""
    unsigned = zlib.crc32(user_id.bytes)
    return unsigned - 2**32 if unsigned >= 2**31 else unsigned


_COUNT_LIVE_PLAYLISTS = text(
    "SELECT count(*) FROM playlist WHERE user_id = :user_id AND deleted_at IS NULL"
)

_TRACK_EXISTS = text("SELECT 1 FROM track WHERE id = :id")

# `track_count` y `unresolved_count` se reparten las filas por tener pista (spec M20 [DM-2]).
_SUMMARY_COLUMNS = (
    "p.id, p.name, p.description, p.created_at, p.updated_at, p.revision, "
    "p.origin_provider, p.origin_external_id, p.imported_at, "
    "p.saved_from_mix_kind, p.saved_from_mix_title, "
    "(SELECT count(*) FROM playlist_item i "
    " WHERE i.playlist_id = p.id AND i.track_id IS NOT NULL) AS track_count, "
    "(SELECT count(*) FROM playlist_item i "
    " WHERE i.playlist_id = p.id AND i.track_id IS NULL) AS unresolved_count"
)

_LIST = text(
    f"SELECT {_SUMMARY_COLUMNS} FROM playlist p "
    "WHERE p.user_id = :user_id AND p.deleted_at IS NULL "
    "ORDER BY p.updated_at DESC, p.id DESC"
)

_LIST_BY_IDS = text(
    f"SELECT {_SUMMARY_COLUMNS} FROM playlist p "
    "WHERE p.id = ANY(:ids) AND p.user_id = :user_id AND p.deleted_at IS NULL"
)

_GET = text(
    f"SELECT {_SUMMARY_COLUMNS} FROM playlist p "
    "WHERE p.id = :playlist_id AND p.user_id = :user_id AND p.deleted_at IS NULL"
)

# Lectura del detalle: FOR SHARE impide que un escritor confirme entre esta
# sentencia y la de los ítems, así que `revision` e ítems son del mismo estado.
_GET_STABLE = text(
    f"SELECT {_SUMMARY_COLUMNS} FROM playlist p "
    "WHERE p.id = :playlist_id AND p.user_id = :user_id AND p.deleted_at IS NULL "
    "FOR SHARE OF p"
)

# Sólo filas con pista: las otras salen por `_UNRESOLVED_ITEMS`. `position` sigue siendo
# la real (puede haber huecos entre las que salen aquí).
_ITEMS = text(
    "SELECT id, track_id, position, added_at FROM playlist_item "
    "WHERE playlist_id = :playlist_id AND track_id IS NOT NULL ORDER BY position"
)

_UNRESOLVED_ITEMS = text(
    "SELECT i.id, i.position, i.added_at, i.resolution_id, r.state AS resolution_state, "
    "r.target_title, r.target_artists, r.target_album, r.target_duration_s "
    "FROM playlist_item i JOIN match_resolution r ON r.id = i.resolution_id "
    "WHERE i.playlist_id = :playlist_id AND i.track_id IS NULL ORDER BY i.position"
)

# Importación en curso de la playlist, con lo que falta por resolver. `total` son todas
# las filas de la playlist, resueltas o no.
_ACTIVE_IMPORT = text(
    "SELECT pi.id, pi.state, "
    "(SELECT count(*) FROM playlist_item i JOIN match_resolution r ON r.id = i.resolution_id "
    " WHERE i.playlist_id = pi.playlist_id AND i.track_id IS NULL "
    " AND r.state IN ('queued', 'transient_failure')) AS pending, "
    "(SELECT count(*) FROM playlist_item i WHERE i.playlist_id = pi.playlist_id) AS total "
    "FROM playlist_import pi "
    "WHERE pi.playlist_id = :playlist_id AND pi.user_id = :user_id "
    "AND pi.state IN ('reading', 'resolving') "
    "ORDER BY pi.created_at DESC, pi.id DESC LIMIT 1"
)

_INSERT_PLAYLIST = text(
    "INSERT INTO playlist (id, user_id, name, description) "
    "VALUES (:id, :user_id, :name, :description)"
)

_INSERT_ITEM = text(
    "INSERT INTO playlist_item (id, playlist_id, track_id, position) "
    "VALUES (:id, :playlist_id, :track_id, :position)"
)

_BUMP_REVISION = text(
    "UPDATE playlist SET revision = revision + 1, updated_at = now() "
    "WHERE id = :playlist_id RETURNING revision"
)

_ITEM_COUNT = text("SELECT count(*) FROM playlist_item WHERE playlist_id = :playlist_id")

_TRACK_ALREADY_IN_PLAYLIST = text(
    "SELECT 1 FROM playlist_item WHERE playlist_id = :playlist_id AND track_id = :track_id LIMIT 1"
)

_ITEM_POSITION = text(
    "SELECT position FROM playlist_item WHERE id = :item_id AND playlist_id = :playlist_id"
)

_DELETE_ITEM = text("DELETE FROM playlist_item WHERE id = :item_id AND playlist_id = :playlist_id")

# Cierra el hueco que deja un ítem quitado.
_CLOSE_GAP = text(
    "UPDATE playlist_item SET position = position - 1 "
    "WHERE playlist_id = :playlist_id AND position > :removed_position"
)

_SHIFT_UP_RANGE = text(
    "UPDATE playlist_item SET position = position + 1 "
    "WHERE playlist_id = :playlist_id AND position >= :low AND position < :high"
)

_SHIFT_DOWN_RANGE = text(
    "UPDATE playlist_item SET position = position - 1 "
    "WHERE playlist_id = :playlist_id AND position > :low AND position <= :high"
)

_SET_ITEM_POSITION = text(
    "UPDATE playlist_item SET position = :position "
    "WHERE id = :item_id AND playlist_id = :playlist_id"
)

_SOFT_DELETE = text(
    "UPDATE playlist SET deleted_at = now(), revision = revision + 1, updated_at = now() "
    "WHERE id = :playlist_id RETURNING revision"
)


_STATUS_BY_RESOLUTION_STATE = {
    "queued": UnresolvedItemStatus.PENDING,
    "transient_failure": UnresolvedItemStatus.PENDING,
    "needs_choice": UnresolvedItemStatus.NEEDS_PICK,
    "no_candidates": UnresolvedItemStatus.NOT_FOUND,
    "insufficient_metadata": UnresolvedItemStatus.NOT_FOUND,
    "dismissed": UnresolvedItemStatus.NOT_FOUND,
    "expired": UnresolvedItemStatus.NOT_FOUND,
}


def unresolved_status_of(resolution_state: str) -> UnresolvedItemStatus:
    """Estado visible de una fila sin pista según su expediente (spec M20 §1.5).

    Un estado desconocido (p. ej. un `resolved_*` sin pista, que no debería ocurrir) es
    `not_found` y se registra: mejor una fila inerte que un 500 en todo el detalle.
    """
    status = _STATUS_BY_RESOLUTION_STATE.get(resolution_state)
    if status is None:
        logger.warning("playlist: fila sin pista con expediente en estado %r", resolution_state)
        return UnresolvedItemStatus.NOT_FOUND
    return status


def _unresolved_from_row(row) -> UnresolvedItemRecord:
    return UnresolvedItemRecord(
        item_id=row.id,
        position=row.position,
        added_at=row.added_at,
        resolution_id=row.resolution_id,
        status=unresolved_status_of(row.resolution_state),
        title=row.target_title,
        artists=[str(name) for name in row.target_artists],
        album=row.target_album,
        duration_ms=None if row.target_duration_s is None else row.target_duration_s * 1000,
    )


def _summary_from_row(row) -> PlaylistSummary:
    origin = (
        None
        if row.origin_provider is None
        else PlaylistOrigin(
            provider=row.origin_provider,
            external_id=row.origin_external_id,
            imported_at=row.imported_at,
        )
    )
    return PlaylistSummary(
        id=row.id,
        name=row.name,
        description=row.description,
        track_count=row.track_count,
        created_at=row.created_at,
        updated_at=row.updated_at,
        revision=row.revision,
        unresolved_count=row.unresolved_count,
        origin=origin,
        saved_from_mix=(
            None
            if row.saved_from_mix_kind is None or row.saved_from_mix_title is None
            else SavedFromMix(kind=row.saved_from_mix_kind, title=row.saved_from_mix_title)
        ),
    )


async def _lock(
    connection: AsyncConnection, user_id: uuid.UUID, playlist_id: uuid.UUID
) -> int | None:
    """Bloquea la playlist del usuario y devuelve su revisión, o None."""
    row = (
        await connection.execute(_LOCK_PLAYLIST, {"playlist_id": playlist_id, "user_id": user_id})
    ).first()
    return None if row is None else row.revision


def _revision_conflicts(current: int, expected: int | None) -> bool:
    return expected is not None and expected != current


async def _bump_revision(connection: AsyncConnection, playlist_id: uuid.UUID) -> int:
    return (await connection.execute(_BUMP_REVISION, {"playlist_id": playlist_id})).scalar_one()


async def _item_count(connection: AsyncConnection, playlist_id: uuid.UUID) -> int:
    return (await connection.execute(_ITEM_COUNT, {"playlist_id": playlist_id})).scalar_one()


async def lock_playlist_creation(connection: AsyncConnection, user_id: uuid.UUID) -> None:
    """Toma el lock de altas de playlist del usuario (clave 7) hasta el fin de la transacción."""
    await acquire_playlist_create_lock(
        connection,
        objid=_create_lock_objid(user_id),
        lock_timeout_ms=_CREATE_LOCK_TIMEOUT_MS,
    )


async def count_live_playlists(connection: AsyncConnection, user_id: uuid.UUID) -> int:
    """Playlists del usuario sin las borradas en blando (`deleted_at IS NULL`)."""
    result = await connection.execute(_COUNT_LIVE_PLAYLISTS, {"user_id": user_id})
    return int(result.scalar_one())


async def _track_exists(connection: AsyncConnection, track_id: uuid.UUID) -> bool:
    return (await connection.execute(_TRACK_EXISTS, {"id": track_id})).first() is not None


async def append_item(
    connection: AsyncConnection, playlist_id: uuid.UUID, track_id: uuid.UUID, position: int
) -> uuid.UUID:
    # M24d §4.6: con bloqueo y en la transacción de la escritura. Cubre `add_item` y la pista inicial; `mix_save`
    # resuelve su lote por su cuenta y usa `append_locked_item`.
    return await append_locked_item(
        connection, playlist_id, await lock_live_track_id(connection, track_id), position
    )


async def append_locked_item(
    connection: AsyncConnection, playlist_id: uuid.UUID, track_id: uuid.UUID, position: int
) -> uuid.UUID:
    """Inserta con una pista que el llamante **ya** resolvió con `lock_live_track_ids` en esta transacción.

    Para quien añade un lote (`mix_save`): una resolución por lote y no una consulta por ítem.
    """
    item_id = uuid.uuid4()
    await connection.execute(
        _INSERT_ITEM,
        {"id": item_id, "playlist_id": playlist_id, "track_id": track_id, "position": position},
    )
    return item_id


async def read_summary(
    connection: AsyncConnection, user_id: uuid.UUID, playlist_id: uuid.UUID
) -> PlaylistSummary:
    row = (
        await connection.execute(_GET, {"playlist_id": playlist_id, "user_id": user_id})
    ).one()
    return _summary_from_row(row)


async def create_playlist(
    connection: AsyncConnection,
    user_id: uuid.UUID,
    name: str,
    description: str | None,
    initial_track_id: uuid.UUID | None,
    *,
    max_playlists: int = MAX_PLAYLISTS_PER_USER,
) -> WriteOutcome:
    """Crea la playlist, con su pista inicial si la hay, en la transacción actual.

    `name` y `description` llegan ya limpios (`rules`). Si la pista no existe o
    se llegó al tope, no se escribe nada: la comprobación va antes del INSERT.
    """
    await acquire_playlist_create_lock(
        connection,
        objid=_create_lock_objid(user_id),
        lock_timeout_ms=_CREATE_LOCK_TIMEOUT_MS,
    )
    live_count = (
        await connection.execute(_COUNT_LIVE_PLAYLISTS, {"user_id": user_id})
    ).scalar_one()
    if not can_create_playlist(live_count, max_playlists):
        return WriteOutcome(WriteStatus.LIMIT_REACHED)
    if initial_track_id is not None and not await _track_exists(connection, initial_track_id):
        return WriteOutcome(WriteStatus.UNKNOWN_TRACK)

    playlist_id = uuid.uuid4()
    await connection.execute(
        _INSERT_PLAYLIST,
        {"id": playlist_id, "user_id": user_id, "name": name, "description": description},
    )
    item_id = None
    if initial_track_id is not None:
        item_id = await append_item(connection, playlist_id, initial_track_id, 0)
    summary = await read_summary(connection, user_id, playlist_id)
    return WriteOutcome(
        WriteStatus.OK,
        revision=summary.revision,
        playlist=summary,
        item_id=item_id,
        position=None if item_id is None else 0,
    )


async def list_playlists(connection: AsyncConnection, user_id: uuid.UUID) -> list[PlaylistSummary]:
    """Playlists vivas del usuario, la más recientemente cambiada primero."""
    rows = (await connection.execute(_LIST, {"user_id": user_id})).all()
    return [_summary_from_row(row) for row in rows]


async def list_playlists_by_ids(
    connection: AsyncConnection, user_id: uuid.UUID, playlist_ids: list[uuid.UUID]
) -> list[PlaylistSummary]:
    """Resumen de las playlists vivas del usuario entre `playlist_ids`; el resto no sale."""
    if not playlist_ids:
        return []
    rows = (
        await connection.execute(_LIST_BY_IDS, {"ids": playlist_ids, "user_id": user_id})
    ).all()
    return [_summary_from_row(row) for row in rows]


async def get_playlist(
    connection: AsyncConnection, user_id: uuid.UUID, playlist_id: uuid.UUID
) -> PlaylistDetail | None:
    """La playlist con sus ítems en orden, o None si no es una viva del usuario."""
    # Sin límite, un escritor que tarde dejaría esta lectura esperando al
    # `FOR SHARE` hasta el timeout del cliente.
    await connection.execute(text(f"SET LOCAL lock_timeout = '{_READ_LOCK_TIMEOUT_MS}ms'"))
    try:
        row = (
            await connection.execute(_GET_STABLE, {"playlist_id": playlist_id, "user_id": user_id})
        ).first()
    except DBAPIError as exc:
        if not is_lock_timeout(exc):
            raise
        raise DatabaseUnavailableError(
            f"No se pudo leer la playlist dentro de {_READ_LOCK_TIMEOUT_MS} ms: "
            "hay una escritura en curso."
        ) from exc
    if row is None:
        return None
    item_rows = (await connection.execute(_ITEMS, {"playlist_id": playlist_id})).all()
    items = [
        PlaylistItemRecord(
            item_id=item.id, track_id=item.track_id, position=item.position, added_at=item.added_at
        )
        for item in item_rows
    ]
    unresolved_rows = (
        await connection.execute(_UNRESOLVED_ITEMS, {"playlist_id": playlist_id})
    ).all()
    active_row = (
        await connection.execute(_ACTIVE_IMPORT, {"playlist_id": playlist_id, "user_id": user_id})
    ).first()
    active_import = (
        None
        if active_row is None
        else ActiveImport(
            id=active_row.id,
            state=active_row.state,
            pending=active_row.pending,
            total=active_row.total,
        )
    )
    return PlaylistDetail(
        _summary_from_row(row),
        items,
        [_unresolved_from_row(unresolved) for unresolved in unresolved_rows],
        active_import,
    )


async def read_owned_track_ids(
    connection: AsyncConnection, user_id: uuid.UUID, playlist_id: uuid.UUID
) -> list[uuid.UUID] | None:
    """Los `track_id` de una playlist viva del usuario, en orden visible, o None
    si no lo es. **Sin bloqueo** (ni `FOR SHARE` ni `lock_timeout`): sirve a una
    foto que se toma en una transacción corta, incluida una de solo lectura,
    donde `get_playlist` no puede ejecutarse. No hay `revision` que cuadrar con
    los ítems, así que no hace falta la lectura estable.
    """
    owned = (
        await connection.execute(_GET, {"playlist_id": playlist_id, "user_id": user_id})
    ).first()
    if owned is None:
        return None
    rows = (await connection.execute(_ITEMS, {"playlist_id": playlist_id})).all()
    return [row.track_id for row in rows]


async def update_playlist(
    connection: AsyncConnection,
    user_id: uuid.UUID,
    playlist_id: uuid.UUID,
    changes: PlaylistChanges,
    expected_revision: int | None,
) -> WriteOutcome:
    """Renombra y/o cambia la descripción. Valores ya limpios."""
    current = await _lock(connection, user_id, playlist_id)
    if current is None:
        return WriteOutcome(WriteStatus.NOT_FOUND)
    if _revision_conflicts(current, expected_revision):
        return WriteOutcome(WriteStatus.REVISION_CONFLICT, revision=current)

    assignments = []
    parameters: dict[str, object] = {"playlist_id": playlist_id}
    if changes.name is not None:
        assignments.append("name = :name")
        parameters["name"] = changes.name
    if changes.changes_description:
        assignments.append("description = :description")
        parameters["description"] = changes.description
    if assignments:
        await connection.execute(
            text(f"UPDATE playlist SET {', '.join(assignments)} WHERE id = :playlist_id"),
            parameters,
        )
    await _bump_revision(connection, playlist_id)
    summary = await read_summary(connection, user_id, playlist_id)
    return WriteOutcome(WriteStatus.OK, revision=summary.revision, playlist=summary)


async def delete_playlist(
    connection: AsyncConnection, user_id: uuid.UUID, playlist_id: uuid.UUID
) -> WriteOutcome:
    """Borrado blando (D-180). Sin comparación de revisión: es recuperable."""
    if await _lock(connection, user_id, playlist_id) is None:
        return WriteOutcome(WriteStatus.NOT_FOUND)
    revision = (await connection.execute(_SOFT_DELETE, {"playlist_id": playlist_id})).scalar_one()
    return WriteOutcome(WriteStatus.OK, revision=revision)


async def add_item(
    connection: AsyncConnection,
    user_id: uuid.UUID,
    playlist_id: uuid.UUID,
    track_id: uuid.UUID,
    *,
    allow_duplicate: bool,
    expected_revision: int | None = None,
    max_items: int = MAX_ITEMS_PER_PLAYLIST,
) -> WriteOutcome:
    """Añade la pista al final. Sin `allow_duplicate`, una pista ya presente
    devuelve `ALREADY_PRESENT` sin escribir (D-175)."""
    current = await _lock(connection, user_id, playlist_id)
    if current is None:
        return WriteOutcome(WriteStatus.NOT_FOUND)
    if _revision_conflicts(current, expected_revision):
        return WriteOutcome(WriteStatus.REVISION_CONFLICT, revision=current)
    if not await _track_exists(connection, track_id):
        return WriteOutcome(WriteStatus.UNKNOWN_TRACK, revision=current)
    if not allow_duplicate:
        already = (
            await connection.execute(
                _TRACK_ALREADY_IN_PLAYLIST, {"playlist_id": playlist_id, "track_id": track_id}
            )
        ).first()
        if already is not None:
            return WriteOutcome(WriteStatus.ALREADY_PRESENT, revision=current)
    count = await _item_count(connection, playlist_id)
    if not can_add_item(count, max_items):
        return WriteOutcome(WriteStatus.LIMIT_REACHED, revision=current)

    item_id = await append_item(connection, playlist_id, track_id, count)
    revision = await _bump_revision(connection, playlist_id)
    return WriteOutcome(WriteStatus.OK, revision=revision, item_id=item_id, position=count)


async def remove_item(
    connection: AsyncConnection,
    user_id: uuid.UUID,
    playlist_id: uuid.UUID,
    item_id: uuid.UUID,
    *,
    expected_revision: int | None = None,
) -> WriteOutcome:
    """Quita ese ítem y cierra el hueco. Un ítem que ya no está es `OK` sin
    escribir ni subir la revisión (idempotente)."""
    current = await _lock(connection, user_id, playlist_id)
    if current is None:
        return WriteOutcome(WriteStatus.NOT_FOUND)
    if _revision_conflicts(current, expected_revision):
        return WriteOutcome(WriteStatus.REVISION_CONFLICT, revision=current)

    row = (
        await connection.execute(_ITEM_POSITION, {"item_id": item_id, "playlist_id": playlist_id})
    ).first()
    if row is None:
        return WriteOutcome(WriteStatus.OK, revision=current)
    await connection.execute(_DELETE_ITEM, {"item_id": item_id, "playlist_id": playlist_id})
    await connection.execute(
        _CLOSE_GAP, {"playlist_id": playlist_id, "removed_position": row.position}
    )
    revision = await _bump_revision(connection, playlist_id)
    return WriteOutcome(WriteStatus.OK, revision=revision)


async def move_item(
    connection: AsyncConnection,
    user_id: uuid.UUID,
    playlist_id: uuid.UUID,
    item_id: uuid.UUID,
    to_index: int,
    *,
    expected_revision: int,
) -> WriteOutcome:
    """Deja el ítem en `to_index` (posición final) y desplaza los intermedios.

    Moverlo donde ya está no cambia nada, así que no sube la revisión.
    """
    current = await _lock(connection, user_id, playlist_id)
    if current is None:
        return WriteOutcome(WriteStatus.NOT_FOUND)
    if _revision_conflicts(current, expected_revision):
        return WriteOutcome(WriteStatus.REVISION_CONFLICT, revision=current)

    row = (
        await connection.execute(_ITEM_POSITION, {"item_id": item_id, "playlist_id": playlist_id})
    ).first()
    if row is None:
        return WriteOutcome(WriteStatus.ITEM_NOT_FOUND, revision=current)
    count = await _item_count(connection, playlist_id)
    if not is_valid_move_target(to_index, count):
        return WriteOutcome(WriteStatus.INDEX_OUT_OF_RANGE, revision=current)

    from_index = row.position
    if to_index == from_index:
        return WriteOutcome(WriteStatus.OK, revision=current, item_id=item_id, position=to_index)
    if to_index < from_index:
        await connection.execute(
            _SHIFT_UP_RANGE, {"playlist_id": playlist_id, "low": to_index, "high": from_index}
        )
    else:
        await connection.execute(
            _SHIFT_DOWN_RANGE, {"playlist_id": playlist_id, "low": from_index, "high": to_index}
        )
    await connection.execute(
        _SET_ITEM_POSITION,
        {"playlist_id": playlist_id, "item_id": item_id, "position": to_index},
    )
    revision = await _bump_revision(connection, playlist_id)
    return WriteOutcome(WriteStatus.OK, revision=revision, item_id=item_id, position=to_index)
