"""SQL de la memoria de candidatos.

Tablas compartidas, sin usuario: `mix_candidate_resolution`, `graph_track_duration` y, para R2, lectura
del catálogo. Las claves llegan en lote con `unnest`. `now()` es el del servidor (se lee en la misma
sentencia). Sin registros: nada aquí debe salir a un log.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from melora.catalog.normalization import NORMALIZER_VERSION
from melora.personalization.candidate_memory import (
    UNRESOLVED_MEMORY_TTL,
    DurationState,
    MemoryHit,
    classify_duration,
    combine_provider_durations,
    is_current,
)
from melora.personalization.profile import TrackKey

_KEYS = "unnest(CAST(:artist_keys AS text[]), CAST(:title_keys AS text[])) AS k(artist_key, title_key)"

_SELECT_MEMORY = text(
    "SELECT m.artist_key, m.title_key, m.normalizer_version, m.outcome, m.track_id, m.expires_at, "
    f"now() AS db_now FROM {_KEYS} "
    "JOIN mix_candidate_resolution m ON m.artist_key = k.artist_key AND m.title_key = k.title_key"
)

# R2: igualdad exacta de claves, sin trigramas. El artista principal es `track.primary_artist_id`
# (no se necesita `track_artist`). Una pista fusionada (A) **cuenta como su superviviente** (B): la clave
# que casaba con A sigue casando, y devuelve B (son datos del usuario: candidatos de mezclas
# y loved). Se resuelve un salto en la propia consulta (`COALESCE`), válido porque la fusión mantiene las
# cadenas comprimidas a un salto. Un solo salto a propósito: 0071 comprime las cadenas y hay
# prueba (`test_chain_is_compressed_to_one_hop`); con cadenas largas (p. ej. `TrackAlias`, no
# implementada) hay que revisar este sitio. Si dos pistas casan, gana la más antigua (orden estable).
_SELECT_EXACT = text(
    "SELECT DISTINCT ON (k.artist_key, k.title_key) k.artist_key, k.title_key, "
    "COALESCE(t.merged_into_id, t.id) AS track_id "
    f"FROM {_KEYS} "
    "JOIN artist a ON a.name_normalized = k.artist_key "
    "JOIN track t ON t.primary_artist_id = a.id AND t.title_normalized = k.title_key "
    "ORDER BY k.artist_key, k.title_key, t.created_at, t.id"
)

_SELECT_DURATIONS = text(
    "SELECT d.provider, d.artist_key, d.title_key, d.normalizer_version, d.duration_s, d.expires_at, "
    f"now() AS db_now FROM {_KEYS} "
    "JOIN graph_track_duration d ON d.artist_key = k.artist_key AND d.title_key = k.title_key "
    "AND d.provider = ANY(CAST(:readable AS text[]))"
)

_UPSERT_MEMORY = text(
    "INSERT INTO mix_candidate_resolution "
    "(artist_key, title_key, normalizer_version, outcome, track_id, checked_at, expires_at) "
    "VALUES (:artist_key, :title_key, :version, :outcome, :track_id, now(), "
    "CASE WHEN CAST(:ttl_seconds AS double precision) IS NULL THEN NULL "
    "ELSE now() + make_interval(secs => CAST(:ttl_seconds AS double precision)) END) "
    "ON CONFLICT (artist_key, title_key) DO UPDATE SET "
    "normalizer_version = EXCLUDED.normalizer_version, outcome = EXCLUDED.outcome, "
    "track_id = EXCLUDED.track_id, checked_at = EXCLUDED.checked_at, expires_at = EXCLUDED.expires_at"
)


def _key_params(keys: list[TrackKey]) -> dict[str, list[str]]:
    return {
        "artist_keys": [artist_key for artist_key, _ in keys],
        "title_keys": [title_key for _, title_key in keys],
    }


class PostgresCandidateMemoryStore:
    """R0 (memoria), R2 (coincidencia exacta con el catálogo) y duraciones de Last.fm, por lotes."""

    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine

    async def decided(self, keys: list[TrackKey]) -> dict[TrackKey, MemoryHit]:
        """R0: decisiones vigentes. Ignora versión antigua del normalizador y filas caducadas."""
        if not keys:
            return {}
        async with self._engine.connect() as connection:
            rows = (await connection.execute(_SELECT_MEMORY, _key_params(keys))).all()
        return {
            (row.artist_key, row.title_key): MemoryHit(row.outcome, row.track_id)
            for row in rows
            if is_current(
                normalizer_version=row.normalizer_version,
                expires_at=row.expires_at,
                now=row.db_now,
                current_version=NORMALIZER_VERSION,
            )
        }

    async def exact_catalog_matches(self, keys: list[TrackKey]) -> dict[TrackKey, uuid.UUID]:
        """R2: pista viva cuyo título y artista principal normalizados son exactamente la clave."""
        if not keys:
            return {}
        async with self._engine.connect() as connection:
            rows = (await connection.execute(_SELECT_EXACT, _key_params(keys))).all()
        return {(row.artist_key, row.title_key): row.track_id for row in rows}

    async def durations(
        self,
        keys: list[TrackKey],
        *,
        readable: tuple[str, ...],
        preferred: Mapping[TrackKey, str] | None = None,
    ) -> dict[TrackKey, DurationState]:
        """Una entrada por clave pedida: `Unqueried`, `NoDuration` o `Seconds`.

        Sólo se leen filas de los proveedores `readable`; `preferred` dice qué proveedor aportó cada clave.
        """
        if not keys:
            return {}
        async with self._engine.connect() as connection:
            rows = (
                await connection.execute(_SELECT_DURATIONS, {**_key_params(keys), "readable": list(readable)})
            ).all()
        by_key: dict[TrackKey, dict[str, DurationState]] = {}
        for row in rows:
            by_key.setdefault((row.artist_key, row.title_key), {})[row.provider] = classify_duration(
                duration_s=row.duration_s,
                normalizer_version=row.normalizer_version,
                expires_at=row.expires_at,
                now=row.db_now,
                current_version=NORMALIZER_VERSION,
            )
        wanted = preferred or {}
        return {
            key: combine_provider_durations(by_key.get(key, {}), readable=readable, preferred=wanted.get(key))
            for key in keys
        }

    async def remember_resolved(self, key: TrackKey, track_id: uuid.UUID) -> None:
        """Sin caducidad: una pista del catálogo no caduca."""
        async with self._engine.begin() as connection:
            await self.remember_resolved_on(connection, key, track_id)

    async def remember_resolved_on(
        self, connection: AsyncConnection, key: TrackKey, track_id: uuid.UUID
    ) -> None:
        """Como `remember_resolved`, en la transacción del llamante (la de la materialización)."""
        await self._remember_on(connection, key, "resolved", track_id, None)

    async def remember_no_match(self, key: TrackKey) -> None:
        await self._remember(key, "no_match", None, UNRESOLVED_MEMORY_TTL.total_seconds())

    async def remember_rejected(self, key: TrackKey) -> None:
        await self._remember(key, "rejected", None, UNRESOLVED_MEMORY_TTL.total_seconds())

    async def _remember(
        self, key: TrackKey, outcome: str, track_id: uuid.UUID | None, ttl_seconds: float | None
    ) -> None:
        async with self._engine.begin() as connection:
            await self._remember_on(connection, key, outcome, track_id, ttl_seconds)

    @staticmethod
    async def _remember_on(
        connection: AsyncConnection,
        key: TrackKey,
        outcome: str,
        track_id: uuid.UUID | None,
        ttl_seconds: float | None,
    ) -> None:
        await connection.execute(
            _UPSERT_MEMORY,
            {
                "artist_key": key[0],
                "title_key": key[1],
                "version": NORMALIZER_VERSION,
                "outcome": outcome,
                "track_id": track_id,
                "ttl_seconds": ttl_seconds,
            },
        )
