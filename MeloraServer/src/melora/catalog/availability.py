"""`TrackAvailability` compartida, derivada solo de assets (ADR-0001 §7, M6 §3.1).

**Nunca de jobs** (D-83): un job de adquisición en vuelo no existe para esta
proyección, sea cual sea su estado. En M6 la semilla no inserta ningún
`AudioAsset`, así que toda pista sale `metadata_only` -- pero eso lo decide
la consulta al no encontrar filas, no un atajo del código que devuelva un
valor fijo. Escribir esa comprobación de verdad, contra las tablas de
verdad, es el motivo explícito por el que M6 crea `audio_asset` y
`track_asset` sin tener todavía ningún audio (m6-catalog.md §2.3).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from uuid import UUID

from sqlalchemy import bindparam, text
from sqlalchemy.ext.asyncio import AsyncConnection


class TrackAvailability(StrEnum):
    """Los tres valores de ADR-0001 §7 / ADR-0011 §8. `metadata_only` es
    normal, no un error (D-38, D-41, D-44).
    """

    METADATA_ONLY = "metadata_only"
    AVAILABLE = "available"
    UNAVAILABLE = "unavailable"


# `bool_or` con `GROUP BY track.id` colapsa el `LEFT JOIN` en un solo valor
# por pista sin necesidad de una subconsulta por asset: una pista sin ninguna
# fila de `track_asset` produce un único grupo con `state` a `NULL`, y
# `bool_or` de una condición sobre `NULL` es `NULL` -- que el `CASE` de abajo
# trata como "ninguna de las dos", cayendo en `metadata_only` exactamente
# como pide la tabla de ADR-0001 §7. El orden de los `WHEN` importa: si hay
# **algún** asset `available`, la pista está disponible aunque otro de sus
# assets esté `missing`; `unavailable` solo se alcanza cuando ningún asset
# enlazado llegó a estar disponible.
_AVAILABILITY_BY_TRACK_SQL = text(
    "SELECT t.id AS track_id, "
    "CASE "
    "WHEN bool_or(a.state = 'available') THEN 'available' "
    "WHEN bool_or(a.state IN ('missing', 'quarantined')) THEN 'unavailable' "
    "ELSE 'metadata_only' "
    "END AS availability "
    "FROM track t "
    "LEFT JOIN track_asset ta ON ta.track_id = t.id "
    "LEFT JOIN audio_asset a ON a.id = ta.asset_id "
    "WHERE t.id IN :track_ids "
    "GROUP BY t.id"
).bindparams(bindparam("track_ids", expanding=True))


async def load_track_availability(
    connection: AsyncConnection, track_ids: Sequence[UUID]
) -> dict[UUID, TrackAvailability]:
    """Disponibilidad compartida de un lote de pistas, en una sola consulta.

    Recibe una `AsyncConnection` ya abierta (no un `AsyncEngine`) para poder
    ejecutarse dentro de la misma conexión/transacción que el resto de
    `catalog/queries.py:get_album_with_tracks`, en vez de abrir una conexión
    aparte por cada llamada.

    El resultado siempre trae una entrada por cada id de `track_ids`, aunque
    la pista no tenga ninguna fila en `track_asset`: el llamador no debería
    tener que distinguir "no hay fila" de "`metadata_only`", que es
    exactamente lo mismo desde este contrato (ADR-0001 §7).
    """
    if not track_ids:
        return {}

    rows = (
        await connection.execute(_AVAILABILITY_BY_TRACK_SQL, {"track_ids": list(track_ids)})
    ).mappings().all()
    resolved = {row["track_id"]: TrackAvailability(row["availability"]) for row in rows}

    return {
        track_id: resolved.get(track_id, TrackAvailability.METADATA_ONLY)
        for track_id in track_ids
    }


@dataclass(frozen=True, slots=True)
class PlayableAsset:
    """El asset reproducible de una pista, con su duración **medida** (D-126).

    Par inseparable a propósito, no dos campos sueltos: un `asset_id` sin la
    duración con la que se midió su fichero no sirve para dibujar la barra de
    progreso (ADR-0011 §7.1), y dos campos independientes arriesgarían que uno
    quedara `None` mientras el otro no, algo que aquí no puede pasar porque
    `duration_ms_measured` es columna `NOT NULL` de `audio_asset` (migración
    `0006_catalog.py`).
    """

    asset_id: UUID
    duration_ms_measured: int


# El asset que una fila de pista referencia para reproducir (ADR-0011 §7.1),
# junto con su duración medida (D-126): se trae en la misma consulta porque
# ya toca `audio_asset`, sin abrir una segunda. Solo assets `available`: es la
# misma condición que hace `available` a la pista en
# `_AVAILABILITY_BY_TRACK_SQL`, de modo que "hay referencia de audio" y "la
# disponibilidad compartida es `available`" nunca discrepan. Si una pista
# tiene varios, gana el primario, luego el enlazado más recientemente, y el id
# como último desempate para que la elección sea determinista entre llamadas.
# Es dato de la pool compartida: no lee `job` ni `job_requester` (D-83).
_PLAYABLE_ASSET_BY_TRACK_SQL = text(
    "SELECT DISTINCT ON (ta.track_id) ta.track_id, a.id AS asset_id, "
    "a.duration_ms_measured "
    "FROM track_asset ta "
    "JOIN audio_asset a ON a.id = ta.asset_id "
    "WHERE ta.track_id IN :track_ids AND a.state = 'available' "
    "ORDER BY ta.track_id, ta.is_primary DESC, ta.bound_at DESC, a.id"
).bindparams(bindparam("track_ids", expanding=True))


async def load_playable_asset_ids(
    connection: AsyncConnection, track_ids: Sequence[UUID]
) -> dict[UUID, PlayableAsset]:
    """`track_id -> PlayableAsset` para las pistas con un asset reproducible.

    A diferencia de `load_track_availability`, **omite** las pistas sin asset
    reproducible en vez de rellenarlas: la ausencia es el `audio: null` del
    contrato.
    """
    if not track_ids:
        return {}
    rows = (
        await connection.execute(_PLAYABLE_ASSET_BY_TRACK_SQL, {"track_ids": list(track_ids)})
    ).mappings().all()
    return {
        row["track_id"]: PlayableAsset(
            asset_id=row["asset_id"], duration_ms_measured=row["duration_ms_measured"]
        )
        for row in rows
    }
