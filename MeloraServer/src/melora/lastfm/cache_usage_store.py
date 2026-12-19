"""Contabilidad y desalojo de las cachés de Last.fm. Rol del worker.

Medición: `sum(pg_column_size(fila))` por fuente. Es un escaneo de lectura sin bloqueos (nada de `VACUUM FULL`),
una vez por hora, y cuenta el tamaño de los valores de las filas sin índices ni TOAST aparte: una aproximación
estable, no el tamaño en disco. Una fuente con hijas en cascada (artista, etiqueta) cuenta la fila y sus hijas,
que es lo que libera borrarla, así que lo medido y lo desalojado coinciden.

Desalojo: por cada paso de `plan_eviction`, un solo `DELETE` de las filas más antiguas (`last_used_at` o
`checked_at`) hasta cubrir los bytes pedidos. Nunca toca señales ni recomendaciones. Nunca baja `readiness`
por sí solo: las semillas activas se tocan en cada evaluación, así que son las más recientes.

Logs: sólo recuentos y bytes.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from dataclasses import dataclass

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from melora.lastfm.cache_budget import (
    CATEGORY_CHARTS,
    CATEGORY_QUOTA_BYTES,
    CATEGORY_GRAPH,
    CATEGORY_LOVED,
    CATEGORY_OF_SOURCE,
    CATEGORY_PROFILE,
    EVICTION_ORDER,
    EVICTION_THRESHOLD_BYTES,
    EvictionStep,
    QUOTA_BYTES,
    SOURCE_ARTIST_CACHE,
    SOURCE_CANDIDATE_MEMORY,
    SOURCE_LOVED_SIGNALS,
    SOURCE_OTHER_SIGNALS,
    SOURCE_RECOMMENDATION_SETS,
    SOURCE_TAG_CACHE,
    SOURCE_TRACK_DURATION,
    category_totals,
    is_over_quota,
    plan_eviction,
    plan_quota_eviction,
)

logger = logging.getLogger(__name__)


def _children(parent_alias: str, key: str, tables: tuple[str, ...]) -> str:
    return "".join(
        f" + COALESCE((SELECT SUM(pg_column_size(h)) FROM {table} h "
        f"WHERE h.provider = {parent_alias}.provider AND h.{key} = {parent_alias}.{key}), 0)"
        for table in tables
    )


@dataclass(frozen=True, slots=True)
class _Source:
    table: str
    #: Expresión del tamaño de una fila `c` (con sus hijas) y condición que la acota.
    row_size: str
    where: str = "TRUE"
    #: Columna por la que se desaloja, la más antigua primero. `None`: no desalojable.
    age_column: str | None = None


# Nombres de tabla y expresiones son constantes de este módulo: nada viene de fuera.
_SOURCES: dict[str, _Source] = {
    SOURCE_LOVED_SIGNALS: _Source("personalization_signal", "pg_column_size(c)", "c.kind = 'loved'"),
    SOURCE_OTHER_SIGNALS: _Source("personalization_signal", "pg_column_size(c)", "c.kind <> 'loved'"),
    SOURCE_RECOMMENDATION_SETS: _Source("recommendation_set", "pg_column_size(c)"),
    SOURCE_TAG_CACHE: _Source(
        "graph_tag",
        "pg_column_size(c)" + _children("c", "tag_key", ("graph_tag_track",)),
        where="c.provider = 'lastfm'",
        age_column="last_used_at",
    ),
    SOURCE_ARTIST_CACHE: _Source(
        "graph_artist",
        "pg_column_size(c)"
        + _children("c", "artist_key", ("graph_similar_artist", "graph_artist_tag", "graph_artist_top_track")),
        where="c.provider = 'lastfm'",
        age_column="last_used_at",
    ),
    SOURCE_TRACK_DURATION: _Source(
        "graph_track_duration", "pg_column_size(c)", where="c.provider = 'lastfm'", age_column="checked_at"
    ),
    SOURCE_CANDIDATE_MEMORY: _Source("mix_candidate_resolution", "pg_column_size(c)", age_column="checked_at"),
}
assert set(EVICTION_ORDER) <= {name for name, source in _SOURCES.items() if source.age_column}
assert set(_SOURCES) == set(CATEGORY_OF_SOURCE)


def _measure_sql(source: _Source) -> str:
    return f"SELECT COALESCE(SUM({source.row_size}), 0) FROM {source.table} c WHERE {source.where}"


def _evict_sql(source: _Source) -> str:
    # `cumulative - bytes < :needed`: la fila que cruza el umbral también se borra, así que se libera lo pedido.
    return (
        f"WITH sized AS (SELECT c.ctid AS row_id, c.{source.age_column} AS age, {source.row_size} AS bytes "
        f"FROM {source.table} c WHERE {source.where}), "
        "running AS (SELECT row_id, bytes, SUM(bytes) OVER (ORDER BY age, row_id) AS cumulative FROM sized), "
        "victims AS (SELECT row_id, bytes FROM running WHERE cumulative - bytes < :needed), "
        f"deleted AS (DELETE FROM {source.table} WHERE ctid IN (SELECT row_id FROM victims) RETURNING ctid) "
        "SELECT COUNT(*), COALESCE(SUM(v.bytes), 0) FROM victims v"
    )


_UPSERT_USAGE = text(
    "INSERT INTO lastfm_cache_usage (category, bytes, measured_at) VALUES (:category, :bytes, now()) "
    "ON CONFLICT (category) DO UPDATE SET bytes = EXCLUDED.bytes, measured_at = EXCLUDED.measured_at"
)
_LAST_USAGE = text("SELECT category, bytes FROM lastfm_cache_usage")


@dataclass(frozen=True, slots=True)
class CachePassResult:
    by_category: dict[str, int]
    evicted_rows: dict[str, int]


class PostgresCacheUsageStore:
    def __init__(
        self,
        engine: AsyncEngine,
        *,
        eviction_threshold_bytes: int = EVICTION_THRESHOLD_BYTES,
        quota_bytes: int = QUOTA_BYTES,
        category_quotas: Mapping[str, int] = CATEGORY_QUOTA_BYTES,
    ) -> None:
        self._engine = engine
        self._threshold = eviction_threshold_bytes
        self._quota = quota_bytes
        self._category_quotas = category_quotas

    async def measure(self) -> dict[str, int]:
        """Mide, escribe `lastfm_cache_usage` (las cuatro categorías) y devuelve los bytes por categoría."""
        async with self._engine.connect() as connection:
            by_category = category_totals(await self.measure_sources(connection))
        async with self._engine.begin() as connection:
            for category, size in by_category.items():
                await connection.execute(_UPSERT_USAGE, {"category": category, "bytes": size})
        return by_category

    async def over_quota(self, category: str) -> bool:
        """Barata: lee lo último medido. Sin medición todavía, no hay freno."""
        async with self._engine.connect() as connection:
            rows = (await connection.execute(_LAST_USAGE)).all()
        return is_over_quota(
            category, {row[0]: int(row[1]) for row in rows}, self._quota, self._category_quotas
        )

    async def evict(self) -> dict[str, int]:
        """Mide y desaloja lo necesario para bajar del umbral. Devuelve las filas borradas por fuente."""
        async with self._engine.begin() as connection:
            return await self.evict_in(connection)

    async def evict_in(self, connection: AsyncConnection) -> dict[str, int]:
        """Como `evict`, en la transacción de quien llama (las pruebas la deshacen)."""
        evicted: dict[str, int] = {}
        # Primero las cuotas por categoría; se vuelve a medir y luego la red de seguridad global.
        quota_plan = plan_quota_eviction(await self.measure_sources(connection), self._category_quotas)
        await self._apply(connection, quota_plan, evicted)
        global_plan = plan_eviction(await self.measure_sources(connection), self._threshold)
        await self._apply(connection, global_plan, evicted)
        return evicted

    async def _apply(
        self, connection: AsyncConnection, plan: tuple[EvictionStep, ...], evicted: dict[str, int]
    ) -> None:
        for step in plan:
            rows, freed = (
                await connection.execute(text(_evict_sql(_SOURCES[step.source])), {"needed": step.bytes_to_free})
            ).one()
            evicted[step.source] = evicted.get(step.source, 0) + int(rows)
            logger.info("lastfm.cache_evicted source=%s rows=%d bytes=%d", step.source, rows, freed)

    async def run_pass(self) -> CachePassResult:
        """La tarea horaria: mide, desaloja si hace falta y vuelve a medir para que la cuota vea lo nuevo."""
        by_category = await self.measure()
        evicted: dict[str, int] = {}
        private = by_category[CATEGORY_LOVED] + by_category[CATEGORY_PROFILE]
        if private >= self._quota:
            # Nada de esto se desaloja y congela las cachés compartidas: que el operador lo vea. Sin nombres.
            logger.warning("lastfm.cache_private_over_quota private_bytes=%d quota_bytes=%d", private, self._quota)
        over_category_quota = any(by_category[c] >= quota for c, quota in self._category_quotas.items())
        if over_category_quota or by_category[CATEGORY_GRAPH] + by_category[CATEGORY_CHARTS] > self._threshold:
            evicted = await self.evict()
            by_category = await self.measure()
        logger.info("lastfm.cache_usage %s", sorted(by_category.items()))
        return CachePassResult(by_category, evicted)

    async def measure_sources(self, connection: AsyncConnection) -> dict[str, int]:
        sizes: dict[str, int] = {}
        for name, source in _SOURCES.items():
            sizes[name] = int((await connection.execute(text(_measure_sql(source)))).scalar_one())
        return sizes
