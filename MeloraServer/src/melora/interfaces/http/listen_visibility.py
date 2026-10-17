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

from melora.catalog.artist_visibility import artist_visible_sql, track_on_album_page_sql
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

# Añadir a una playlist (D-177) admite pistas sin audio, así que no sirve la
# condición de la escucha. Invariante: se puede añadir exactamente lo que puede
# salir como fila de catálogo para el usuario, porque `add_to_playlist` se anuncia
# en esas filas. Desde M10 incluye las de Liked: «ya likeada por ti», para que un
# like que dejó de verse pueda seguir añadiéndose a una playlist y repetirse
# (§2.2.3). La ingesta de `listen` NO usa esto (H1 de M8). Espera `:user_id`.
TRACK_ADDABLE_TO_PLAYLIST_SQL = text(
    "SELECT 1 FROM track t WHERE t.id = :track_id "
    f"AND {NOT_MERGED_CONDITION_SQL} AND ("
    f"{ON_YOUR_SERVER_CONDITION_SQL} "
    f"OR {track_on_album_page_sql('t.id')} "
    "OR EXISTS ("
    "  SELECT 1 FROM playlist_item pi JOIN playlist pl ON pl.id = pi.playlist_id "
    "  WHERE pi.track_id = t.id AND pl.user_id = :user_id"
    ") OR EXISTS ("
    "  SELECT 1 FROM listen l WHERE l.track_id = t.id AND l.user_id = :user_id"
    ") OR EXISTS ("
    "  SELECT 1 FROM track_like tl WHERE tl.track_id = t.id AND tl.user_id = :user_id"
    "))"
)


async def is_track_visible_to_user(
    connection: AsyncConnection, user_id: UUID, track_id: UUID
) -> bool:
    result = await connection.execute(
        TRACK_VISIBLE_TO_USER_SQL, {"track_id": track_id, "user_id": user_id}
    )
    return result.first() is not None


async def is_track_addable_by_user(
    connection: AsyncConnection, user_id: UUID, track_id: UUID
) -> bool:
    result = await connection.execute(
        TRACK_ADDABLE_TO_PLAYLIST_SQL, {"track_id": track_id, "user_id": user_id}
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
