"""Candidatos a pista duplicada, para la administración del catálogo (M24d S6a, spec m24d-merge §2.1 y §5.3).

Es dato de catálogo: ninguna consulta toca estado de usuario (D-363.4). Una página cuesta tres consultas
(los pares, el total y los resúmenes de todas sus pistas juntas), no una por pista.

`has_audio` es §4.3 (un `track_asset` principal con el `audio_asset` disponible), el mismo predicado que
la función del merge (0071). No se reutiliza `load_track_availability`, porque cuenta cualquier asset
disponible aunque no sea el principal. `is_downloading` es el de la cola de administración
(`acquisition.admin_queue`): un job en `downloading` o `validating`.
"""

from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from melora.acquisition.admin_queue import _RUNNING_STATES_SQL
from melora.matching.settings import DurationThresholds
from melora.platform.errors import DatabaseUnavailableError

#: El corte de §5.3: el `tolerated_s` de la banda de duración del matching, en milisegundos.
TOLERATED_DELTA_MS = DurationThresholds().tolerated_s * 1000

MAX_PAGE_SIZE = 50

# El mismo fragmento sirve a la página y al total, para que no puedan discrepar. `{dismissal}` es
# `NOT EXISTS` (lista normal) o `EXISTS` (los descartados).
_PAIRS_FROM_WHERE = (
    "FROM track a JOIN track b "
    "  ON a.id < b.id "
    " AND a.primary_artist_id = b.primary_artist_id "
    " AND a.title_normalized = b.title_normalized "
    " AND a.version_type = b.version_type "
    "WHERE a.merged_into_id IS NULL AND b.merged_into_id IS NULL "
    "  AND abs(a.duration_ms_canonical - b.duration_ms_canonical) <= :tolerated_ms "
    "  AND {dismissal} (SELECT 1 FROM catalog_duplicate_dismissal d "
    "                   WHERE d.kind = 'track' AND d.low_id = a.id AND d.high_id = b.id) "
)
_CURSOR_CLAUSE = " AND (a.id, b.id) > (CAST(:cursor_low AS uuid), CAST(:cursor_high AS uuid)) "

_PAGE_HEAD = (
    "SELECT a.id AS low_id, b.id AS high_id, "
    "       abs(a.duration_ms_canonical - b.duration_ms_canonical) AS delta_ms "
)
_PAGE_TAIL = "ORDER BY a.id, b.id LIMIT :limit"

#: §4.3, el mismo predicado que 0071 (paso 11a). Lo reutiliza la vista previa del merge, que no puede
#: discrepar del merge. Espera una tabla `track` con alias `t`.
HAS_AUDIO_SQL = (
    "EXISTS (SELECT 1 FROM track_asset ta JOIN audio_asset aa ON aa.id = ta.asset_id "
    "        WHERE ta.track_id = t.id AND ta.is_primary AND aa.state = 'available')"
)

_SUMMARIES_SQL = text(
    "SELECT t.id, t.title, ar.name AS artist_name, t.duration_ms_canonical AS duration_ms, "
    "       t.version_type, "
    f"       {HAS_AUDIO_SQL} AS has_audio, "
    "       EXISTS (SELECT 1 FROM acquisition_job j WHERE j.track_id = t.id "
    f"              AND j.state IN {_RUNNING_STATES_SQL}) AS is_downloading "
    "FROM track t JOIN artist ar ON ar.id = t.primary_artist_id "
    "WHERE t.id = ANY(:ids)"
)


@dataclass(frozen=True, slots=True)
class TrackSummary:
    id: UUID
    title: str
    artist_name: str
    duration_ms: int
    version_type: str
    has_audio: bool
    is_downloading: bool


@dataclass(frozen=True, slots=True)
class TrackPair:
    low: TrackSummary
    high: TrackSummary
    duration_delta_ms: int

    @property
    def pair_key(self) -> str:
        return f"{self.low.id}:{self.high.id}"


@dataclass(frozen=True, slots=True)
class DuplicatePage:
    pairs: list[TrackPair]
    next_cursor: str | None
    total: int


async def load_track_summaries(connection: AsyncConnection, ids: list[UUID]) -> dict[UUID, TrackSummary]:
    """Los resumenes de varias pistas en una consulta, con el mismo `has_audio` que el merge. Tambien resuelve las
    ya fusionadas (el registro de merges las ensena)."""
    if not ids:
        return {}
    rows = (await connection.execute(_SUMMARIES_SQL, {"ids": ids})).mappings()
    return {
        row["id"]: TrackSummary(
            id=row["id"],
            title=row["title"],
            artist_name=row["artist_name"],
            duration_ms=row["duration_ms"],
            version_type=row["version_type"],
            has_audio=row["has_audio"],
            is_downloading=row["is_downloading"],
        )
        for row in rows
    }


class InvalidCursorError(ValueError):
    """El cursor no es `<uuid>:<uuid>`."""


def parse_cursor(cursor: str) -> tuple[UUID, UUID]:
    low, separator, high = cursor.partition(":")
    try:
        if not separator:
            raise ValueError(cursor)
        return UUID(low), UUID(high)
    except ValueError as exc:
        raise InvalidCursorError("cursor inválido") from exc


class DuplicateCandidatesReader:
    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine

    async def list_tracks(
        self, *, limit: int, cursor: str | None, dismissed: bool
    ) -> DuplicatePage:
        """Una página de pares de pistas (`dismissed` elige entre los candidatos y los descartados)."""
        dismissal = "EXISTS" if dismissed else "NOT EXISTS"
        where = _PAIRS_FROM_WHERE.format(dismissal=dismissal)
        params: dict[str, object] = {"tolerated_ms": TOLERATED_DELTA_MS}
        page_sql = _PAGE_HEAD + where
        if cursor is not None:
            cursor_low, cursor_high = parse_cursor(cursor)
            page_sql += _CURSOR_CLAUSE
            params |= {"cursor_low": str(cursor_low), "cursor_high": str(cursor_high)}
        page_sql += _PAGE_TAIL
        try:
            async with self._engine.connect() as connection:
                # Una fila de más dice si hay página siguiente sin una consulta aparte.
                rows = (
                    await connection.execute(text(page_sql), params | {"limit": limit + 1})
                ).mappings().all()
                total = (
                    await connection.execute(
                        text("SELECT count(*) " + where), {"tolerated_ms": TOLERATED_DELTA_MS}
                    )
                ).scalar_one()
                has_more = len(rows) > limit
                rows = rows[:limit]
                ids = list({row[key] for row in rows for key in ("low_id", "high_id")})
                summaries = await load_track_summaries(connection, ids)
        except (OSError, SQLAlchemyError) as exc:
            raise DatabaseUnavailableError("No se pudieron leer los candidatos a duplicado.") from exc
        pairs = [
            TrackPair(summaries[row["low_id"]], summaries[row["high_id"]], row["delta_ms"])
            for row in rows
        ]
        next_cursor = pairs[-1].pair_key if has_more and pairs else None
        return DuplicatePage(pairs=pairs, next_cursor=next_cursor, total=total)
