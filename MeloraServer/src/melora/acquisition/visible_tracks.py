"""Pistas del catálogo «visibles» para un usuario (D-150), en el dominio.

Vivía en `interfaces/http/` porque lo usaba el filtro de resultados externos;
el servicio de lotes (m14 §3.1, álbum externo) necesita la misma regla y el
dominio no puede importar la capa HTTP, así que se movió aquí tal cual.
"""

from __future__ import annotations

from collections.abc import Sequence
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from melora.acquisition.store import TERMINAL_STATES_SQL

# D-150 en un solo sitio. Espera el alias `t` para `track` y el parámetro
# `:user_id`: una pista sale solo si tiene audio `available` o el usuario tiene
# una solicitud propia viva sobre un job no terminal.
ON_YOUR_SERVER_CONDITION_SQL = (
    "("
    "  EXISTS ("
    "    SELECT 1 FROM track_asset tas JOIN audio_asset aas ON aas.id = tas.asset_id "
    "    WHERE tas.track_id = t.id AND aas.state = 'available'"
    "  ) OR EXISTS ("
    "    SELECT 1 FROM acquisition_job j JOIN job_requester jr ON jr.job_id = j.id "
    "    WHERE j.track_id = t.id AND jr.user_id = :user_id "
    "      AND jr.state IN ('active', 'paused') "
    f"      AND j.state NOT IN ({TERMINAL_STATES_SQL})"
    "  )"
    ")"
)

_CONFIRMED_VISIBLE_TRACKS_SQL = text(
    "SELECT tr.video_id AS video_id, t.id AS track_id "
    "FROM track_recording tr JOIN track t ON t.id = tr.track_id "
    "WHERE tr.video_id = ANY(:video_ids) AND t.merged_into_id IS NULL "
    f"AND {ON_YOUR_SERVER_CONDITION_SQL}"
)


async def find_visible_catalog_tracks(
    connection: AsyncConnection, *, user_id: UUID, video_ids: Sequence[str]
) -> dict[str, UUID]:
    """`video_id` -> `track_id` de las pistas del catálogo visibles para el usuario.

    Es la regla 2 del filtro de resultados externos (identidad confirmada y
    visible), sin la regla del `videoType`, que necesita datos del proveedor.
    """
    rows = (
        await connection.execute(
            _CONFIRMED_VISIBLE_TRACKS_SQL, {"video_ids": list(video_ids), "user_id": user_id}
        )
    ).all()
    return {row.video_id: row.track_id for row in rows}
