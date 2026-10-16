"""Visibilidad al guardar una escucha (M8, hallazgos H1 de auditoría y H3 de revisión).

`playback` no importa `catalog` ni `interfaces` (ADR-0003), así que la regla de
visibilidad no puede vivir en `listen_store`: la aplica la ruta antes de
llamarle. No hay SQL nuevo, solo las dos reglas existentes:

- pista: D-150, `ON_YOUR_SERVER_CONDITION_SQL` (la misma de la búsqueda local);
- artista: `artist_visible_sql` (el único sitio de la regla de artistas).

Una pista o un artista ocultos responden **igual que si no existieran**; así la
ingesta no sirve de oráculo de existencia ni para leer luego su nombre.
"""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from melora.catalog.artist_visibility import artist_visible_sql
from melora.interfaces.http.local_track_search import (
    NOT_MERGED_CONDITION_SQL,
    ON_YOUR_SERVER_CONDITION_SQL,
)
from melora.playback.models import ListenContext, ListenContextKind

# Las mismas dos condiciones que la búsqueda local: una pista fusionada no se
# muestra, así que tampoco se acepta su escucha aunque conserve un asset.
TRACK_VISIBLE_TO_USER_SQL = text(
    "SELECT 1 FROM track t WHERE t.id = :track_id "
    f"AND {NOT_MERGED_CONDITION_SQL} AND {ON_YOUR_SERVER_CONDITION_SQL}"
)
ARTIST_VISIBLE_SQL = text(f"SELECT 1 FROM artist a WHERE a.id = :id AND {artist_visible_sql('a')}")


async def is_track_visible_to_user(
    connection: AsyncConnection, user_id: UUID, track_id: UUID
) -> bool:
    result = await connection.execute(
        TRACK_VISIBLE_TO_USER_SQL, {"track_id": track_id, "user_id": user_id}
    )
    return result.first() is not None


async def context_visible_to_user(
    connection: AsyncConnection, context: ListenContext
) -> ListenContext:
    """Un contexto de artista oculto pasa a `other`, como uno inexistente."""
    if context.artist_id is None:
        return context
    result = await connection.execute(ARTIST_VISIBLE_SQL, {"id": context.artist_id})
    if result.first() is None:
        return ListenContext(ListenContextKind.OTHER)
    return context
