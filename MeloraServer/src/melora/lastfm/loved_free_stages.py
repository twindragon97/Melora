"""Etapas gratuitas de un ítem loved (M22b S4a, spec m22b-s4-resolution §1.1 y §4 pasos 1-3).

R0 (memoria `resolved`), R2 (coincidencia exacta con el catálogo) y el mapeo por `source_reference`.
Ninguna reserva presupuesto: por eso aquí no entra ningún almacén de presupuesto.

R0 es consulta propia y no `PostgresCandidateMemoryStore.decided`: esa lee `expires_at`, columna que
`melora_app` no puede leer (0048, `_CANDIDATE_API_COLUMNS`). Aquí sólo se leen columnas concedidas.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Literal
from urllib.parse import quote

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from melora.catalog.normalization import NORMALIZER_VERSION
from melora.lastfm.loved_item_store import LovedItem
from melora.matching.store import find_resolved_mapping
from melora.personalization.candidate_memory_store import PostgresCandidateMemoryStore

FreeStage = Literal["r0", "r2", "mapping"]

# Un `resolved` no caduca (`remember_resolved_on` guarda TTL nulo), así que no hace falta `expires_at`.
# Si la pista recordada fue fusionada (A), el loved se resuelve directo a su superviviente (B), un salto
# (M24d S4b-2); antes el filtro `IS NULL` la descartaba y el loved caía a etapas más caras.
# Un solo salto a propósito: 0071 comprime las cadenas (`test_chain_is_compressed_to_one_hop`); con cadenas
# largas (p. ej. `TrackAlias`, ADR-0001, no implementada) hay que revisar este sitio.
_SELECT_RESOLVED_MEMORY = text(
    "SELECT COALESCE(t.merged_into_id, t.id) AS track_id FROM mix_candidate_resolution m "
    "JOIN track t ON t.id = m.track_id "
    "WHERE m.artist_key = :artist_key AND m.title_key = :title_key "
    "AND m.outcome = 'resolved' AND m.normalizer_version = :version AND m.track_id IS NOT NULL"
)


@dataclass(frozen=True)
class FreeHit:
    track_id: uuid.UUID
    via: FreeStage
    # Sólo con `via='mapping'`: el expediente ajeno que ya resolvió esa referencia (S4b lo necesita
    # para saber que no es el expediente propio del ítem).
    mapped_resolution_id: uuid.UUID | None = None


def loved_source_reference(item: LovedItem) -> str:
    """Determinista y sin usuario; `quote` hace inyectivo el formato aunque la clave lleve `:`."""
    return (
        f"lastfm:loved:v{item.normalizer_version}:"
        f"{quote(item.artist_key, safe='')}:{quote(item.title_key, safe='')}"
    )


class LovedFreeStages:
    def __init__(self, engine: AsyncEngine, memory_store: PostgresCandidateMemoryStore) -> None:
        self._engine = engine
        self._memory_store = memory_store

    async def find(self, item: LovedItem) -> FreeHit | None:
        track_id = await self._remembered_resolved(item)
        if track_id is not None:
            return FreeHit(track_id, "r0")
        key = (item.artist_key, item.title_key)
        # `exact_catalog_matches` devuelve como mucho una pista por clave (DISTINCT ON, la más antigua),
        # igual que lo consume M23b: la presencia de la clave es el acierto.
        exact = await self._memory_store.exact_catalog_matches([key])
        if key in exact:
            return FreeHit(exact[key], "r2")
        async with self._engine.connect() as connection:
            mapped = await find_resolved_mapping(connection, loved_source_reference(item))
        if mapped is not None:
            resolution_id, mapped_track_id = mapped
            return FreeHit(mapped_track_id, "mapping", mapped_resolution_id=resolution_id)
        return None

    async def _remembered_resolved(self, item: LovedItem) -> uuid.UUID | None:
        async with self._engine.connect() as connection:
            row = (
                await connection.execute(
                    _SELECT_RESOLVED_MEMORY,
                    {
                        "artist_key": item.artist_key,
                        "title_key": item.title_key,
                        "version": NORMALIZER_VERSION,
                    },
                )
            ).first()
        return None if row is None else row.track_id
