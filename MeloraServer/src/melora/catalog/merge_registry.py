"""El registro de merges de pistas y de artistas, para «Merge history» (M24d S8, spec m24d-merge §2.4).

Todo sale de `catalog_merge` y de las filas de catalogo, **nunca** de `catalog_merge_moved_row` (`melora_app` no
tiene privilegio sobre ella). `can_undo` y `undo_blocked_by` reusan los predicados SQL de `merge_undo`, los mismos
que usa la ruta de undo para decir que merge bloquea, y se aplican en el **orden de la funcion** `catalog_undo_merge`
(0072): ya deshecho, luego merge posterior, luego audio cambiado (solo en pistas). El primero que se cumple es el motivo.

`actor_display_name` se resuelve al leer desde `actor_user_id` (la FK es `ON DELETE SET NULL`).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Literal
from uuid import UUID

from sqlalchemy import Row, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine

from melora.catalog.duplicate_candidates import (
    MAX_PAGE_SIZE,
    ArtistSummary,
    TrackSummary,
    load_artist_summaries,
    load_track_summaries,
)
from melora.catalog.merge_undo import AUDIO_CHANGED_SQL, LATER_MERGE_SQL, UndoBlockReason
from melora.platform.errors import DatabaseUnavailableError

DELETED_USER_NAME = "deleted user"

MergeKind = Literal["track", "artist"]

_EPOCH =datetime(1970, 1, 1, tzinfo=timezone.utc)
_ONE_MICROSECOND = timedelta(microseconds=1)

# Lista blanca de `kind`: lo que se interpola en el SQL sale de aqui (un `KeyError` si no esta), nunca del cliente.
_ALLOWED_KINDS = {"track": "track", "artist": "artist"}


def _page_head(kind: MergeKind) -> str:
    # `LATER_MERGE_SQL` ya compara `later.kind = m.kind`, y `AUDIO_CHANGED_SQL` da falso solo en un merge de artista
    # (`audio_asset_ids` vacio): ninguna de las dos necesita rama por `kind`.
    table = _ALLOWED_KINDS[kind]  # el valor saneado se usa tambien en el literal de `WHERE`
    return (
        "SELECT m.id, m.kind, m.absorbed_id, m.survivor_id, m.reason, m.merged_at, m.undone_at, "
        "       u.display_name AS actor_display_name, "
        f"       {LATER_MERGE_SQL} AS later_merge, "
        f"       {AUDIO_CHANGED_SQL} AS audio_changed "
        "FROM catalog_merge m "
        f"JOIN {table} absorbed ON absorbed.id = m.absorbed_id "
        f"JOIN {table} survivor ON survivor.id = m.survivor_id "
        "LEFT JOIN app_user u ON u.id = m.actor_user_id "
        f"WHERE m.kind = '{table}' "
    )



_CURSOR_CLAUSE = "AND (m.merged_at, m.id) < (:cursor_merged_at, CAST(:cursor_id AS uuid)) "
_PAGE_TAIL = "ORDER BY m.merged_at DESC, m.id DESC LIMIT :limit"


@dataclass(frozen=True, slots=True)
class MergeRecord:
    merge_id: UUID
    kind: str
    absorbed: TrackSummary | ArtistSummary
    survivor: TrackSummary | ArtistSummary
    actor_display_name: str
    merged_at: datetime
    reason: str | None
    undone_at: datetime | None
    undo_blocked_by: UndoBlockReason | None

    @property
    def can_undo(self) -> bool:
        return self.undo_blocked_by is None


@dataclass(frozen=True, slots=True)
class MergeRegistryPage:
    records: list[MergeRecord]
    next_cursor: str | None


class InvalidMergeCursorError(ValueError):
    """El cursor no es `<microsegundos>:<uuid>`."""


def _encode_cursor(merged_at: datetime, merge_id: UUID) -> str:
    # Microsegundos enteros, no ISO 8601: el `+` de la zona horaria se pierde en una URL sin codificar.
    return f"{(merged_at - _EPOCH) // _ONE_MICROSECOND}:{merge_id}"


def _decode_cursor(cursor: str) -> tuple[datetime, UUID]:
    microseconds, separator, merge_id = cursor.partition(":")
    try:
        if not separator:
            raise ValueError(cursor)
        return _EPOCH + int(microseconds) * _ONE_MICROSECOND, UUID(merge_id)
    except (ValueError, OverflowError) as exc:
        raise InvalidMergeCursorError("cursor inválido") from exc


def _blocked_by(row: Row[Any]) -> UndoBlockReason | None:
    if row.undone_at is not None:
        return "already_undone"
    if row.later_merge:
        return "later_merge"
    if row.audio_changed:
        return "audio_changed"
    return None


class MergeRegistryReader:
    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine

    async def list_merges(self, *, kind: MergeKind, limit: int, cursor: str | None) -> MergeRegistryPage:
        limit = min(limit, MAX_PAGE_SIZE)
        sql = _page_head(kind)
        params: dict[str, object] = {"limit": limit + 1}
        if cursor is not None:
            cursor_merged_at, cursor_id = _decode_cursor(cursor)
            sql += _CURSOR_CLAUSE
            params |= {"cursor_merged_at": cursor_merged_at, "cursor_id": str(cursor_id)}
        try:
            async with self._engine.connect() as connection:
                # Una fila de mas dice si hay pagina siguiente sin una consulta aparte.
                rows = (await connection.execute(text(sql + _PAGE_TAIL), params)).all()
                has_more = len(rows) > limit
                rows = rows[:limit]
                ids = list({entity_id for row in rows for entity_id in (row.absorbed_id, row.survivor_id)})
                load_summaries = load_track_summaries if kind == "track" else load_artist_summaries
                summaries = await load_summaries(connection, ids)
        except (OSError, SQLAlchemyError) as exc:
            raise DatabaseUnavailableError("No se pudo leer el registro de merges.") from exc
        records = [
            MergeRecord(
                merge_id=row.id,
                kind=row.kind,
                absorbed=summaries[row.absorbed_id],
                survivor=summaries[row.survivor_id],
                actor_display_name=row.actor_display_name or DELETED_USER_NAME,
                merged_at=row.merged_at,
                reason=row.reason,
                undone_at=row.undone_at,
                undo_blocked_by=_blocked_by(row),
            )
            for row in rows
        ]
        next_cursor = _encode_cursor(rows[-1].merged_at, rows[-1].id) if has_more and rows else None
        return MergeRegistryPage(records=records, next_cursor=next_cursor)
