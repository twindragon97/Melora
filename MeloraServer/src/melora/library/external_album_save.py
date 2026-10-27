"""Guardar un álbum externo: la parte transaccional de `PUT /me/library/external-albums` (D-257 §2).

Pasos 3, 6 y 7 de la especificación `saved-album-import.md`; la red (`fetch_album`)
queda fuera y la hace la ruta entre el paso 3 y el 6. Sin E/S de red.

`import_and_save` abre **una** transacción: bloqueo consultivo del usuario (clave
11) -> tope diario -> `write_album_import` -> auditoría -> `put_saved_album`.
El bloqueo va antes de contar para que dos PUT concurrentes del mismo usuario no
pasen el tope a la vez. Los fallos de base de datos (incluido el `lock_timeout`)
salen como `DatabaseUnavailableError`, que la ruta traduce a 503.
"""

from __future__ import annotations

import uuid
import zlib
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from melora.audit import store as audit_store
from melora.audit.actor_snapshot import load_audit_actor
from melora.audit.entry import (
    AlbumBrowseId,
    AuditAction,
    AuditEntry,
    AuditOutcome,
    AuditResource,
    AuditResourceType,
    ChangeSummary,
)
from melora.catalog.album_import import AlbumImportPlan, write_album_import
from melora.data.advisory_lock import acquire_album_import_lock
from melora.library.saved_album_store import put_saved_album, put_saved_album_at
from melora.library.saved_external_album_store import (
    delete_external_save,
    saved_at_of_external_album,
)
from melora.platform.errors import MeloraError

ALBUM_IMPORT_PROVIDER = "youtube_music"

#: Álbumes creados por usuario y 24 h (D-257); `MELORA_ALBUM_IMPORT_DAILY_CAP` lo cambia.
DEFAULT_ALBUM_IMPORT_DAILY_CAP = 20

ALBUM_IMPORT_DAILY_CAP_ERROR_CODE = "catalog.album_import_daily_cap"
ALBUM_IMPORT_DAILY_CAP_HTTP_STATUS = 429

# Ventana deslizante: una fila de exactamente 24 h ya no cuenta. Usa el índice
# parcial `ix_audit_event_actor_user_id` (0007) y filtra `action` sobre las filas
# del usuario. `now()` de la base, el mismo reloj que sella `occurred_at`.
_COUNT_CREATED_SQL = text(
    "SELECT count(*) FROM audit_event "
    "WHERE actor_user_id = :user_id AND action = :action "
    "AND occurred_at > now() - interval '24 hours'"
)

_SELECT_IMPORTED_ALBUM_SQL = text(
    "SELECT album_id FROM album_provider_ref WHERE provider = :provider AND external_id = :external_id"
)


class AlbumImportDailyCapReachedError(MeloraError):
    """El usuario ya creó `limit` álbumes importados en las últimas 24 h."""

    code = ALBUM_IMPORT_DAILY_CAP_ERROR_CODE
    http_status = ALBUM_IMPORT_DAILY_CAP_HTTP_STATUS

    def __init__(self, *, limit: int) -> None:
        super().__init__(f"Tope diario de álbumes importados alcanzado: {limit}.")
        self.limit = limit


@dataclass(frozen=True, slots=True)
class SaveResult:
    album_id: uuid.UUID
    saved_at: datetime


def _lock_objid(user_id: uuid.UUID) -> int:
    """CRC32 del `user_id` como `int4` con signo; ver `advisory-lock-keys.md`."""
    unsigned = zlib.crc32(user_id.bytes)
    return unsigned - 2**32 if unsigned >= 2**31 else unsigned


async def find_imported_album(connection: AsyncConnection, browse_id: str) -> uuid.UUID | None:
    """Álbum del catálogo que ya es la copia de `browse_id`, o `None` (paso 3)."""
    result = await connection.execute(
        _SELECT_IMPORTED_ALBUM_SQL,
        {"provider": ALBUM_IMPORT_PROVIDER, "external_id": browse_id},
    )
    return result.scalar_one_or_none()


async def _save_keeping_legacy_date(
    connection: AsyncConnection, user_id: uuid.UUID, album_id: uuid.UUID, browse_id: str
) -> datetime:
    """Guarda el álbum; si el usuario aún tiene la fila antigua de `browse_id`
    (la conversión de arranque no la ha tocado), la absorbe en la misma transacción:
    conserva su fecha original y la borra, como hace la conversión. Sin esto el
    álbum quedaría guardado dos veces."""
    legacy_saved_at = await saved_at_of_external_album(connection, user_id, browse_id)
    if legacy_saved_at is not None:
        await put_saved_album_at(connection, user_id, album_id, legacy_saved_at)
        await delete_external_save(connection, user_id, browse_id)
    return await put_saved_album(connection, user_id, album_id)


async def save_existing(
    engine: AsyncEngine, *, user_id: uuid.UUID, album_id: uuid.UUID, browse_id: str
) -> SaveResult:
    """Guarda una copia que ya existe (paso 3 -> 7). Idempotente: si ya estaba
    guardada, devuelve el `saved_at` original."""
    async with engine.begin() as connection:
        saved_at = await _save_keeping_legacy_date(connection, user_id, album_id, browse_id)
    return SaveResult(album_id=album_id, saved_at=saved_at)


async def import_and_save(
    engine: AsyncEngine,
    *,
    user_id: uuid.UUID,
    session_id: uuid.UUID | None,
    plan: AlbumImportPlan,
    artwork_id: uuid.UUID | None,
    daily_cap: int,
    lock_timeout_ms: int,
) -> SaveResult:
    """Pasos 6 y 7 en una sola transacción; lanza `AlbumImportDailyCapReachedError`
    sin escribir nada si el usuario ya está en su tope.

    Si se perdió la carrera (`created=False`) se reutiliza el álbum ganador, no se
    audita y no cuenta para el tope. Guardar va en la misma transacción: o queda
    importado y guardado, o ninguna de las dos cosas.
    """
    async with engine.begin() as connection:
        await acquire_album_import_lock(
            connection, objid=_lock_objid(user_id), lock_timeout_ms=lock_timeout_ms
        )
        # Otro usuario pudo crear la copia entre el paso 3 de la ruta y este bloqueo:
        # guardar una copia existente no cuesta tope y no se audita (nada se creó).
        winner_album_id = await find_imported_album(connection, plan.browse_id)
        if winner_album_id is not None:
            saved_at = await _save_keeping_legacy_date(
                connection, user_id, winner_album_id, plan.browse_id
            )
            return SaveResult(album_id=winner_album_id, saved_at=saved_at)
        await _ensure_under_cap(connection, user_id, daily_cap)
        imported = await write_album_import(connection, plan, artwork_id=artwork_id)
        if imported.created:
            await _record_created(
                connection,
                user_id=user_id,
                session_id=session_id,
                album_id=imported.album_id,
                browse_id=plan.browse_id,
                tracks_created=imported.tracks_created,
                tracks_reused=imported.tracks_reused,
            )
        saved_at = await _save_keeping_legacy_date(
            connection, user_id, imported.album_id, plan.browse_id
        )
    return SaveResult(album_id=imported.album_id, saved_at=saved_at)


async def count_recent_imports(connection: AsyncConnection, user_id: uuid.UUID) -> int:
    """Álbumes que `user_id` creó en las últimas 24 h (la cuenta del tope)."""
    result = await connection.execute(
        _COUNT_CREATED_SQL,
        {
            "user_id": user_id,
            "action": AuditAction.CATALOG_ALBUM_IMPORT_CREATED.value,
        },
    )
    return int(result.scalar_one())


async def _ensure_under_cap(connection: AsyncConnection, user_id: uuid.UUID, limit: int) -> None:
    if await count_recent_imports(connection, user_id) >= limit:
        raise AlbumImportDailyCapReachedError(limit=limit)


async def _record_created(
    connection: AsyncConnection,
    *,
    user_id: uuid.UUID,
    session_id: uuid.UUID | None,
    album_id: uuid.UUID,
    browse_id: str,
    tracks_created: int,
    tracks_reused: int,
) -> None:
    actor = await load_audit_actor(connection, user_id=user_id, session_id=session_id)
    await audit_store.record(
        connection,
        AuditEntry(
            action=AuditAction.CATALOG_ALBUM_IMPORT_CREATED,
            outcome=AuditOutcome.SUCCEEDED,
            actor=actor,
            resource=AuditResource(AuditResourceType.ALBUM, album_id),
            change_summary=ChangeSummary.album_import_created(
                AlbumBrowseId(browse_id), tracks_created, tracks_reused
            ),
        ),
    )
