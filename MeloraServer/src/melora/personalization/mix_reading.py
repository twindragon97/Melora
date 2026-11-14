"""Lectura de los mixes de un usuario (M23b S14, generation §8). Sólo `SELECT`.

El mix vigente es `mix.current_generation`: sus pistas son los `mix_item` de esa generación,
en orden de `position`. Toda consulta filtra por `mix.user_id`, así que el mix de otro usuario
se comporta como uno inexistente.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from datetime import datetime
from typing import Final
from uuid import UUID

from sqlalchemy import bindparam, text
from sqlalchemy.ext.asyncio import AsyncConnection

#: Artistas que acompañan a cada mix en la lista.
ARTIST_NAMES_PER_MIX: Final = 3

_MIX_COLUMNS = (
    "m.id, m.kind, m.slot, m.generated_at, m.current_generation, m.title, m.seed_kind, m.seed_name, "
    "m.origin, m.is_filling, "
    # Una vez por pista viva, igual que `_CURRENT_TRACKS`: el recuento debe coincidir con lo que devuelve el detalle.
    "(SELECT count(DISTINCT COALESCE(t.merged_into_id, t.id)) FROM mix_item mi JOIN track t ON t.id = mi.track_id "
    "WHERE mi.mix_id = m.id AND mi.generation = m.current_generation) AS item_count"
)
_LIST_MIXES = text(
    f"SELECT {_MIX_COLUMNS} FROM mix m WHERE m.user_id = :user_id AND m.origin = 'system' "
    "ORDER BY CASE m.kind WHEN 'daily' THEN 0 WHEN 'discovery' THEN 1 WHEN 'deep_cuts' THEN 2 "
    "WHEN 'artist' THEN 3 WHEN 'genre' THEN 4 ELSE 5 END, m.slot, m.display_order, m.id"
)
_GET_MIX = text(f"SELECT {_MIX_COLUMNS} FROM mix m WHERE m.user_id = :user_id AND m.id = :mix_id")
# Las dos consultas leen la pista **viva** (`COALESCE(merged_into_id, id)`, spec m24d §4.2) y sólo su primera
# aparición por mix: `mix_item` no se reescribe al fusionar y la lista puede llevar A y B a la vez. Un solo salto
# a propósito: 0071 comprime las cadenas (`test_chain_is_compressed_to_one_hop`); si apareciera `TrackAlias`
# (ADR-0001, no implementada) habría que revisar estos sitios.
_CURRENT_TRACKS = text(
    "SELECT track_id FROM ("
    "SELECT COALESCE(t.merged_into_id, t.id) AS track_id, mi.position, "
    "row_number() OVER (PARTITION BY COALESCE(t.merged_into_id, t.id) ORDER BY mi.position) AS occurrence "
    "FROM mix_item mi JOIN mix m ON m.id = mi.mix_id "
    "AND m.user_id = :user_id AND mi.generation = m.current_generation "
    "JOIN track t ON t.id = mi.track_id "
    "WHERE mi.mix_id = :mix_id"
    ") ranked WHERE occurrence = 1 ORDER BY position"
)
# Los artistas se cuentan por pista viva y una vez: el duplicado no debe pesar doble (se enseñan en la lista).
_PRIMARY_ARTISTS = text(
    "SELECT ranked.mix_id, a.id AS artist_id, a.name FROM ("
    "SELECT mi.mix_id, COALESCE(t.merged_into_id, t.id) AS live_id, mi.position, "
    "row_number() OVER (PARTITION BY mi.mix_id, COALESCE(t.merged_into_id, t.id) ORDER BY mi.position) "
    "AS occurrence "
    "FROM mix_item mi JOIN mix m ON m.id = mi.mix_id AND m.user_id = :user_id "
    "AND mi.generation = m.current_generation "
    "JOIN track t ON t.id = mi.track_id "
    "WHERE mi.mix_id IN :mix_ids"
    ") ranked JOIN track live ON live.id = ranked.live_id JOIN artist a ON a.id = live.primary_artist_id "
    "WHERE ranked.occurrence = 1 ORDER BY ranked.mix_id, ranked.position"
).bindparams(bindparam("mix_ids", expanding=True))


@dataclass(frozen=True, slots=True)
class MixSummary:
    id: UUID
    kind: str
    slot: int
    generated_at: datetime
    item_count: int
    artist_names: tuple[str, ...]
    #: NULL en filas anteriores a 0051 que aún no se han republicado.
    title: str | None
    #: `(seed_kind, seed_name)`; `None` en daily, discovery y deep_cuts.
    seed: tuple[str, str] | None
    origin: str
    is_filling: bool
    generation: int


def _top_artist_names(rows: list[tuple[UUID, UUID, str]]) -> dict[UUID, tuple[str, ...]]:
    """Los más presentes por mix; el empate lo gana el que suena antes (las filas vienen por posición)."""
    counts: dict[UUID, Counter[tuple[UUID, str]]] = {}
    for mix_id, artist_id, name in rows:
        # `Counter` conserva el orden de inserción, y `most_common` es estable en los empates.
        counts.setdefault(mix_id, Counter())[(artist_id, name)] += 1
    return {
        mix_id: tuple(name for (_, name), _ in counter.most_common(ARTIST_NAMES_PER_MIX))
        for mix_id, counter in counts.items()
    }


async def _with_artist_names(
    connection: AsyncConnection, user_id: UUID, mixes: list[object]
) -> list[MixSummary]:
    names: dict[UUID, tuple[str, ...]] = {}
    if mixes:
        result = await connection.execute(
            _PRIMARY_ARTISTS, {"user_id": user_id, "mix_ids": [row.id for row in mixes]}  # type: ignore[attr-defined]
        )
        names = _top_artist_names([(row.mix_id, row.artist_id, row.name) for row in result])
    return [
        MixSummary(
            id=row.id,  # type: ignore[attr-defined]
            kind=row.kind,  # type: ignore[attr-defined]
            slot=row.slot,  # type: ignore[attr-defined]
            generated_at=row.generated_at,  # type: ignore[attr-defined]
            item_count=row.item_count,  # type: ignore[attr-defined]
            artist_names=names.get(row.id, ()),  # type: ignore[attr-defined]
            title=row.title,  # type: ignore[attr-defined]
            seed=(
                None
                if row.seed_kind is None or row.seed_name is None  # type: ignore[attr-defined]
                else (row.seed_kind, row.seed_name)  # type: ignore[attr-defined]
            ),
            origin=row.origin,  # type: ignore[attr-defined]
            is_filling=row.is_filling,  # type: ignore[attr-defined]
            generation=row.current_generation,  # type: ignore[attr-defined]
        )
        for row in mixes
    ]


async def list_mixes(connection: AsyncConnection, user_id: UUID) -> list[MixSummary]:
    """Sólo `origin = system`: Daily por `slot`, Discovery, Deep Cuts, Artist, Genre y Radio, cada
    familia por `display_order`. Las radios `on_demand` sólo se abren por id."""
    rows = list((await connection.execute(_LIST_MIXES, {"user_id": user_id})).all())
    return await _with_artist_names(connection, user_id, rows)


async def get_mix(
    connection: AsyncConnection, user_id: UUID, mix_id: UUID
) -> tuple[MixSummary, list[UUID]] | None:
    """El mix y los `track_id` de su generación vigente en orden; `None` si no es de `user_id`."""
    row = (await connection.execute(_GET_MIX, {"user_id": user_id, "mix_id": mix_id})).first()
    if row is None:
        return None
    (summary,) = await _with_artist_names(connection, user_id, [row])
    tracks = await connection.execute(_CURRENT_TRACKS, {"user_id": user_id, "mix_id": mix_id})
    return summary, [track_id for (track_id,) in tracks]
